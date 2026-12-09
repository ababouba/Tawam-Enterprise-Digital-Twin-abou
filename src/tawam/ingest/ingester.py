"""The single writer.

SPDX-License-Identifier: Apache-2.0

Every event enters through here, whatever its source. Responsibilities, in order:

1. **Validate** — schema, event type declared by a known office, object references present,
   timestamps plausible (not in the far future, not before the twin existed).
2. **Deduplicate** — on ``(source, event_id)``. Same hash: ignore. Different hash: reject,
   dead-letter, and raise ``governance.conflict.detected`` so the audit trail says what
   happened.
3. **Append** — one transaction per batch, so a cursor reader never sees a half batch.
4. **Report** — accepted, duplicate, rejected counts and why, for the readiness report.

A single ingest lock (the store's advisory lock / SQLite's BEGIN IMMEDIATE) makes this the
only writer, which is what lets projections read "everything with seq > cursor" safely.
"""

from __future__ import annotations

import contextlib
import threading
from collections.abc import Iterable, Sequence
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from typing import Any

from pydantic import ValidationError as PydanticValidationError

from tawam.catalog import Catalogue
from tawam.contracts import Event, ObjectRef, utc_now
from tawam.store.base import AppendResult, Store


class ValidationError(ValueError):
    """The event cannot enter the twin. Carries the machine-readable reason."""

    def __init__(self, reason: str, detail: str = "") -> None:
        super().__init__(f"{reason}: {detail}" if detail else reason)
        self.reason = reason
        self.detail = detail


@dataclass
class IngestSummary:
    accepted: int = 0
    duplicates: int = 0
    rejected: int = 0
    conflicts: int = 0
    seqs: list[int] = field(default_factory=list)
    reasons: dict[str, int] = field(default_factory=dict)

    def add(self, status: str, reason: str = "") -> None:
        if status == "appended":
            self.accepted += 1
        elif status == "duplicate":
            self.duplicates += 1
        else:
            self.conflicts += 1
        if reason:
            self.reasons[reason] = self.reasons.get(reason, 0) + 1

    def as_dict(self) -> dict[str, Any]:
        return {
            "accepted": self.accepted,
            "duplicates": self.duplicates,
            "conflicts": self.conflicts,
            "rejected": self.rejected,
            "reasons": dict(sorted(self.reasons.items())),
        }

    @property
    def total(self) -> int:
        return self.accepted + self.duplicates + self.conflicts + self.rejected


class Ingester:
    def __init__(
        self,
        store: Store,
        catalogue: Catalogue,
        *,
        clock: Any = utc_now,
        max_future_skew: timedelta = timedelta(hours=1),
        earliest: datetime | None = None,
        strict_types: bool = True,
    ) -> None:
        self.store = store
        self.catalogue = catalogue
        self.clock = clock
        self.max_future_skew = max_future_skew
        self.earliest = earliest
        self.strict_types = strict_types
        self._lock = threading.Lock()
        self._known_types = catalogue.emitted_types
        #: Objects that exist already and receive no open/receive event in this batch: their
        #: stock is a given, not a fact the log can explain yet.
        self.opening_balances_enabled = True

    # -- validation --------------------------------------------------------
    def validate(self, event: Event | dict[str, Any], source: str | None = None
                 ) -> tuple[Event, str]:
        """Return ``(event, payload_hash)`` or raise ``ValidationError``."""
        if isinstance(event, dict):
            try:
                event = Event.model_validate({**event, "source": event.get("source") or source})
            except PydanticValidationError as exc:
                raise ValidationError("invalid_envelope", str(exc)) from exc
        elif source is not None and event.source != source:
            raise ValidationError("source_mismatch", f"{event.source} != {source}")

        if self.strict_types and event.type not in self._known_types:
            raise ValidationError(
                "undeclared_event_type",
                f"{event.type} is not declared under `emits` in catalog.yaml",
            )
        if not event.objects:
            raise ValidationError("no_objects", "an event must reference at least one object")
        for obj in event.objects:
            if not obj.type or not obj.id:
                raise ValidationError("invalid_object_ref", str(obj))
            if any(c.isspace() for c in obj.id):
                raise ValidationError("object_id_has_space", obj.id)

        now = self.clock()
        if event.occurred_at > now + self.max_future_skew:
            raise ValidationError("occurred_in_future", event.occurred_at.isoformat())
        if self.earliest is not None and event.occurred_at < self.earliest:
            raise ValidationError("before_twin_start", event.occurred_at.isoformat())
        if event.recorded_at < event.occurred_at - self.max_future_skew:
            raise ValidationError(
                "recorded_before_occurred", "a fact cannot be learned before it happened"
            )
        return event, event.payload_hash()

    def check(self, event: Event | dict[str, Any], source: str | None = None) -> dict[str, Any]:
        """Validate without writing; used by the readiness report and the CSV importer."""
        try:
            ev, digest = self.validate(event, source)
        except ValidationError as exc:
            return {"ok": False, "reason": exc.reason, "detail": exc.detail}
        return {"ok": True, "type": ev.type, "payload_hash": digest}

    # -- opening balances --------------------------------------------------
    def _opening_balance_fallback(self, events: list[Event]) -> list[dict[str, Any]]:
        """Emit an opening-balance event for stock the log never explains.

        The twin is event-sourced: state must be derivable from events alone. A CSV export
        of "current on-hand" carries no history, so without this the first consumption
        would drive stock negative and every coverage KPI would be wrong. The event says
        exactly what it is — ``reason: opening_balance`` — so an auditor can see that the
        twin's first known stock level was declared, not observed.
        """
        if not self.opening_balances_enabled:
            return []
        touched: dict[str, float] = {}
        for event in events:
            if event.type != "warehouse.stock.moved":
                continue
            item = event.data.get("item_id")
            if not isinstance(item, str):
                continue
            if event.data.get("reason") == "opening_balance":
                touched.pop(item, None)
                continue
            delta = float(event.data.get("delta", 0.0))
            touched[item] = touched.get(item, 0.0) - min(0.0, delta)
        generated: list[dict[str, Any]] = []
        for item, consumed in sorted(touched.items()):
            if consumed <= 0:
                continue
            generated.append(
                {
                    "event_id": f"opening-{item}",
                    "source": "twin",
                    "type": "warehouse.stock.moved",
                    "occurred_at": (events[0].occurred_at if events else self.clock()),
                    "recorded_at": self.clock(),
                    "objects": [{"type": "item", "id": item, "role": ""},
                                {"type": "movement", "id": f"MV-OPENING-{item}",
                                 "role": "output"}],
                    "data": {"item_id": item, "delta": round(consumed, 3),
                             "reason": "opening_balance", "reference": "OPENING",
                             "unit_cost": 0.0},
                }
            )
        return generated

    # -- ingestion ---------------------------------------------------------
    def ingest_one(self, event: Event | dict[str, Any], source: str | None = None
                   ) -> AppendResult:
        with self._lock:
            try:
                ev, digest = self.validate(event, source)
            except ValidationError as exc:
                self._reject(event, exc)
                return AppendResult(None, "conflict", exc.reason)
            result = self.store.append_event(ev, digest)
            if result.status == "conflict":
                self._on_conflict(ev)
            return result

    def ingest_many(self, events: Iterable[Event | dict[str, Any]],
                    source: str | None = None) -> IngestSummary:
        summary = IngestSummary()
        with self._lock:
            valid: list[tuple[Event, str]] = []
            for raw in events:
                try:
                    ev, digest = self.validate(raw, source)
                except ValidationError as exc:
                    self._reject(raw, exc)
                    summary.rejected += 1
                    summary.reasons[exc.reason] = summary.reasons.get(exc.reason, 0) + 1
                    continue
                valid.append((ev, digest))
            if valid and self.opening_balances_enabled:
                generated = self._opening_balance_fallback([ev for ev, _ in valid])
                for raw in generated:
                    try:
                        gv, gdigest = self.validate(raw)
                    except ValidationError:
                        continue
                    valid.insert(0, (gv, gdigest))
            if valid:
                for (ev, _), result in zip(valid, self.store.append_events(valid), strict=True):
                    summary.seqs.append(result.seq or 0)
                    summary.add(result.status, result.detail)
                    if result.status == "conflict":
                        self._on_conflict(ev)
        return summary

    def _reject(self, raw: Any, exc: ValidationError) -> None:
        payload = raw.model_dump(mode="json") if isinstance(raw, Event) else raw
        self.store.dead_letter(
            source=(payload.get("source") if isinstance(payload, dict) else None) or None,
            raw=payload if isinstance(payload, dict) else {"raw": str(payload)},
            reason=f"{exc.reason}: {exc.detail}" if exc.detail else exc.reason,
        )

    def _on_conflict(self, event: Event) -> None:
        """A changed duplicate is a governance event, not a data-plumbing detail."""
        conflict = Event(
            event_id=f"conflict-{event.source}-{event.event_id}",
            source="twin",
            type="governance.conflict.detected",
            occurred_at=self.clock(),
            recorded_at=self.clock(),
            objects=(
                ObjectRef(type="conflict", id=f"{event.source}-{event.event_id}"),
                *event.objects,
            ),
            data={
                "source": event.source,
                "event_id": event.event_id,
                "reason": "payload hash mismatch",
            },
        )
        # The conflict is already in the dead-letter queue; a failure to re-append it must
        # never abort the batch that carries the good events.
        with contextlib.suppress(Exception):
            self.store.append_event(conflict, conflict.payload_hash())


def events_from_rows(rows: Sequence[dict[str, Any]], *, source: str, mapping: dict[str, str],
                     default_type: str | None = None) -> list[dict[str, Any]]:
    """Turn CSV-like rows into event envelopes using a column mapping.

    ``mapping`` maps target field -> source column, e.g.
    ``{"event_id": "id", "type": "kind", "occurred_at": "at", "object_type": "ot",
       "object_id": "oid"}``. Unmapped columns go into ``data`` unchanged, which is what the
    data steward expects: nothing is silently dropped.
    """
    reserved = {"event_id", "type", "occurred_at", "object_type", "object_id", "role",
                "actor_ref", "lifecycle", "recorded_at"}
    out: list[dict[str, Any]] = []
    for index, row in enumerate(rows):
        try:
            envelope: dict[str, Any] = {
                "source": source,
                "event_id": str(row[mapping["event_id"]]),
                "type": str(row.get(mapping.get("type", "type")) or default_type or ""),
                "occurred_at": str(row[mapping["occurred_at"]]),
                "objects": [
                    {
                        "type": str(row[mapping["object_type"]]),
                        "id": str(row[mapping["object_id"]]),
                        "role": str(row.get(mapping.get("role", "role")) or ""),
                    }
                ],
                "data": {},
            }
            for key, column in mapping.items():
                if key in reserved:
                    continue
                if column in row:
                    envelope[key] = row[column]
            envelope.setdefault("actor_ref", row.get(mapping.get("actor_ref", "actor_ref")))
            for column in mapping.values():
                row.pop(column, None)
            envelope["data"] = {k: v for k, v in row.items() if k not in reserved}
            out.append(envelope)
        except KeyError as exc:
            raise ValidationError(
                "mapping_incomplete", f"row {index} lacks column {exc.args[0]}"
            ) from exc
    return out
