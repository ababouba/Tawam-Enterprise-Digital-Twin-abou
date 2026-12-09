"""The data readiness report: what the feed is worth, before anyone trusts a number.

SPDX-License-Identifier: Apache-2.0

SPEC.md puts this at gate L0, ahead of every KPI, because a dashboard built on an incomplete
feed is a confident lie. The report is per source and answers six questions the spec names:

    completeness          how many events carried every required field
    start/complete share  the operations that can actually be timed
    duplicate rate        what the ingester refused, and why
    clock skew            events from after the twin's own clock
    unresolved identity   actor references that are not known pseudonyms
    coverage period       the window the data actually describes, and its lag

Nothing here decides whether the report is *good enough*. A human accepts it per decision
question; the system only measures, and says ``acceptance`` as ``"human"`` rather than
inventing a threshold.
"""

from __future__ import annotations

from collections import Counter, defaultdict
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any

from tawam.catalog import Catalogue
from tawam.contracts import Event, utc_now
from tawam.store.base import Store

#: Fields an event must carry for any downstream claim to be safe. ``actor_ref`` is absent
#: from most machine events by design, so it is not required; the three that are, are the
#: ones a join depends on.
REQUIRED_FIELDS = ("event_id", "source", "type", "occurred_at", "objects")

#: Types whose lifecycle is ``start`` and whose twin is ``complete``, keyed by the prefix that
#: names the pair. The catalogue is the authority on what is emitted; this is how a pair is
#: recognised, and it is derived from the event type rather than hard-coded per office.
START_SUFFIX = ".started"
COMPLETE_SUFFIX = ".completed"


@dataclass
class SourceReport:
    """One row of the report, for one source."""

    source: str
    events: int = 0
    complete_fields: int = 0
    duplicates: int = 0
    duplicate_rate: float = 0.0
    conflicting_duplicates: int = 0
    future_events: int = 0
    unresolved_actors: int = 0
    started: int = 0
    completed: int = 0
    paired: int = 0
    start_complete_share: float = 0.0
    first_event: str | None = None
    last_event: str | None = None
    lag_minutes: float | None = None
    types: int = 0
    notes: list[str] = field(default_factory=list)

    @property
    def completeness_rate(self) -> float:
        return self.complete_fields / self.events if self.events else 0.0

    def as_dict(self) -> dict[str, Any]:
        return {
            "source": self.source,
            "events": self.events,
            "completeness": {
                "complete_fields": self.complete_fields,
                "rate": round(self.completeness_rate, 4) if self.events else None,
            },
            "duplicates": {
                "count": self.duplicates,
                "rate": round(self.duplicate_rate, 4),
                "conflicting": self.conflicting_duplicates,
            },
            "start_complete": {
                "started": self.started,
                "completed": self.completed,
                "paired": self.paired,
                "share": round(self.start_complete_share, 4),
            },
            "clock_skew": {"future_events": self.future_events},
            "identity": {"unresolved_actors": self.unresolved_actors},
            "coverage": {
                "first_event": self.first_event,
                "last_event": self.last_event,
                "lag_minutes": None if self.lag_minutes is None else round(self.lag_minutes, 1),
                "types": self.types,
            },
            "notes": list(self.notes),
        }


@dataclass
class ReadinessReport:
    as_of: str
    acceptance: str
    event_total: int
    sources: list[SourceReport]

    def as_dict(self) -> dict[str, Any]:
        return {
            "as_of": self.as_of,
            "acceptance": self.acceptance,
            "event_total": self.event_total,
            "sources": [row.as_dict() for row in self.sources],
        }

    def source(self, name: str) -> SourceReport | None:
        return next((row for row in self.sources if row.source == name), None)

    @property
    def worst(self) -> SourceReport | None:
        """The source a human should look at first: fewest complete fields per event."""
        rows = [row for row in self.sources if row.events]
        if not rows:
            return None
        return min(rows, key=lambda row: row.complete_fields / row.events)


def _missing_fields(event: Event) -> list[str]:
    missing = []
    for name in REQUIRED_FIELDS:
        value = getattr(event, name, None)
        if value in (None, "", ()):
            missing.append(name)
    return missing


def build_report(
    store: Store,
    catalogue: Catalogue,
    *,
    limit: int = 500_000,
    known_actors: set[str] | None = None,
    clock: Any = utc_now,
) -> ReadinessReport:
    """Measure every source in the log. Pure read: it writes nothing."""
    now = clock().astimezone(UTC)
    rows: list[Event] = [record.event for record in store.read_events(limit=limit)]
    by_source: dict[str, list[Event]] = defaultdict(list)
    for event in rows:
        by_source[event.source or "unknown"].append(event)

    known = known_actors if known_actors is not None else _known_actors(store)

    reports: list[SourceReport] = []
    for source, events in sorted(by_source.items()):
        report = SourceReport(source=source, events=len(events))
        starts: dict[str, datetime] = {}
        completed_keys: set[str] = set()
        seen_key: dict[tuple[str, str], str] = {}
        types: set[str] = set()
        first = last = None
        for event in events:
            types.add(event.type)
            if _missing_fields(event):
                continue
            report.complete_fields += 1
            when = event.occurred_at.astimezone(UTC)
            first = when if first is None or when < first else first
            last = when if last is None or when > last else last
            if when > now:
                report.future_events += 1
            if event.actor_ref and event.actor_ref not in known:
                report.unresolved_actors += 1
            key = (event.source, event.event_id)
            previous = seen_key.get(key)
            if previous is not None:
                report.duplicates += 1
            else:
                seen_key[key] = event.type
            # An operation is pairable when its type names a start or a completion and its
            # payload names the operation; anything else is not an operation.
            operation = str(event.data.get("operation_id") or "")
            if operation and event.type.endswith(START_SUFFIX):
                starts[operation] = when
            elif operation and event.type.endswith(COMPLETE_SUFFIX):
                completed_keys.add(operation)
        report.paired = len(completed_keys & set(starts))
        report.started = len(starts)
        report.completed = len(completed_keys)
        if report.started:
            report.start_complete_share = report.paired / report.started
        elif report.completed:
            # Completions with no start at all: the history cannot time these either, and a
            # share of 0 would understate how badly paired the feed is.
            report.notes.append("completions without any start event")
        if report.events:
            report.duplicate_rate = report.duplicates / report.events
        report.types = len(types)
        report.first_event = first.isoformat().replace("+00:00", "Z") if first else None
        report.last_event = last.isoformat().replace("+00:00", "Z") if last else None
        if last is not None:
            report.lag_minutes = max(0.0, (now - last).total_seconds() / 60.0)
        if report.completeness_rate < 0.98:
            report.notes.append(
                f"{report.events - report.complete_fields} events carry a missing required field"
            )
        reports.append(report)

    declared = set(catalogue.emitted_types)
    emitted = {event.type for event in rows}
    undeclared = sorted(emitted - declared)
    if undeclared:
        # The ingester should have refused these; if any are here, the log predates a check.
        for report in reports:
            report.notes.append(f"{len(undeclared)} event types not declared in the catalogue")

    return ReadinessReport(
        as_of=now.isoformat().replace("+00:00", "Z"),
        acceptance="human",
        event_total=len(rows),
        sources=reports,
    )


def _known_actors(store: Store) -> set[str]:
    """Pseudonyms the twin already knows. Anything else is an unresolved identity."""
    known: set[str] = set()
    try:
        for record in store.list_object_states("agent", limit=1_000):
            actor = record.get("state", {}).get("actor_ref")
            if actor:
                known.add(str(actor))
    except Exception:
        return known
    return known


def duplicate_reasons(summary: Any) -> Counter:
    """Fold an ingest summary's reasons into a counter for the duplicate row."""
    reasons = getattr(summary, "reasons", None) or {}
    return Counter({str(key): int(value) for key, value in dict(reasons).items()})
