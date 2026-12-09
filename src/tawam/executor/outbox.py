"""The outbox executor: the only component that writes outside the twin.

SPDX-License-Identifier: Apache-2.0

Why an outbox and not a direct call: the twin must be able to say, for every external
effect, whether it happened. A network timeout is not a failure, it is an *unknown*, and
retrying an unknown is how companies send two trucks to the same customer. So:

    proposal approved -> outbox row (pending) -> adapter call -> sent | failed | unknown

``unknown`` is reconciled with the external system before any retry, and the idempotency
key is the proposal id, so the adapter itself refuses a duplicate. In the demo the adapter
is a deterministic simulator that records what it was asked to do; in production it is an
ERP client with read-only scope plus the one write endpoint the action declares.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any, Protocol

from tawam.contracts import utc_now
from tawam.store.base import Store, utc_iso


class ExternalAdapter(Protocol):
    """An external system, seen from the twin. Idempotent on ``key`` by contract."""

    name: str

    def send(self, key: str, action: str, params: dict[str, Any]) -> str: ...
    def lookup(self, key: str) -> str | None: ...


@dataclass
class SimulatedERP:
    """A fictional external system: no network, no credentials, fully deterministic.

    It answers with a reference derived from the idempotency key, and remembers what it
    received, which is exactly what a reconciliation compares against.
    """

    name: str = "simulated-erp"
    received: dict[str, tuple[str, dict[str, Any]]] = field(default_factory=dict)
    fail_actions: set[str] = field(default_factory=set)
    timeout_actions: set[str] = field(default_factory=set)

    def send(self, key: str, action: str, params: dict[str, Any]) -> str:
        if action in self.fail_actions:
            raise RuntimeError(f"external system refused {action}")
        if action in self.timeout_actions:
            raise TimeoutError(f"no answer from the external system for {action}")
        if key in self.received:
            return f"ref-{key}"
        self.received[key] = (action, params)
        return f"ref-{key}"

    def lookup(self, key: str) -> str | None:
        return f"ref-{key}" if key in self.received else None


class OutboxExecutor:
    """Implements the ``Executor`` protocol used by the approval graph."""

    def __init__(self, store: Store, audit: Any = None, adapter: ExternalAdapter | None = None,
                 clock: Callable[[], datetime] = utc_now) -> None:
        self.store = store
        self.audit = audit
        self.adapter = adapter or SimulatedERP()
        self.clock = clock

    def execute(self, key: str, action: str, params: dict[str, Any]) -> str:
        # 1. The effect is recorded as pending before the outside world is touched.
        self.store.enqueue_outbox(key, action, params)
        existing = self.store.get_proposal(key)
        if existing is not None and existing.get("status") == "executed":
            # already executed: a retried resume must not send a second time
            for row in self.store.outbox_pending(limit=1000):
                if row["idempotency_key"] == key and row.get("external_ref"):
                    return str(row["external_ref"])
        try:
            ref = self.adapter.send(key, action, params)
        except TimeoutError:
            self.store.outbox_update(key, "unknown", bump_attempts=True)
            if self.audit is not None:
                self.audit.record(actor="executor", action="action.unknown",
                                  object_ref=f"proposal:{key}",
                                  detail={"action": action, "adapter": self.adapter.name})
            # Unknown is not success: the caller sees it and reconciles.
            return "unknown"
        except Exception as exc:  # a refused action is a failure, and retryable by policy
            self.store.outbox_update(key, "failed", bump_attempts=True)
            if self.audit is not None:
                self.audit.record(actor="executor", action="action.failed",
                                  object_ref=f"proposal:{key}",
                                  detail={"action": action, "error": str(exc)[:200]})
            raise
        self.store.outbox_update(key, "sent", ref)
        return ref

    def reconcile(self) -> dict[str, Any]:
        """Resolve every ``unknown`` outbox row against the external system, no retries."""
        resolved, still_unknown = [], []
        for row in self.store.outbox_pending(limit=500):
            if row["status"] != "unknown":
                continue
            ref = self.adapter.lookup(row["idempotency_key"])
            if ref is None:
                still_unknown.append(row["idempotency_key"])
                continue
            self.store.outbox_update(row["idempotency_key"], "sent", ref)
            self.store.set_proposal_status(row["idempotency_key"], "executed", "reconciled")
            resolved.append(row["idempotency_key"])
        return {"resolved": resolved, "still_unknown": still_unknown,
                "at": utc_iso(self.clock())}
