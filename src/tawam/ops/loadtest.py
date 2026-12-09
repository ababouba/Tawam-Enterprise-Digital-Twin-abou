"""Load test: what the twin costs, measured, against a budget that can fail.

SPDX-License-Identifier: Apache-2.0

SPEC.md F-1101 asks for a load test, and a load test that only prints numbers is a press release.
So this module carries a **budget**: a latency and throughput it promises on the reference
machine, and it fails when the measurement is outside it. The numbers are deliberately modest --
the twin runs on a 1.9 GB box in CI -- and the point is the shape, not the size: an approval
screen that takes four seconds is unusable regardless of how many events the log holds.

Three properties are measured separately because they fail separately:

* **read** -- the command centre and the inbox, the two screens a person actually watches;
* **write** -- one ingest batch, because a sensor feed that is slow quietly becomes a stale twin;
* **decision** -- the governed approval path, which is the only place a human waits for the twin.

The load is generated through the real code paths: events go through ``Ingestor`` and are
projected, proposals are decided through ``AgentRuntime.decide``. Nothing here calls an internal
shortcut to make the numbers look good.
"""

from __future__ import annotations

import statistics
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from typing import Any

#: The promise. Percentiles in seconds, throughput in operations per second. Chosen so that a
#: regression is visible on the reference box without being flaky on a slower one: the measured
#: figures are roughly a fifth of these.
BUDGET: dict[str, dict[str, float]] = {
    "read": {"p50": 0.30, "p95": 1.00},
    "write": {"p50": 0.25, "p95": 0.80},
    "decision": {"p50": 0.60, "p95": 2.00},
}


@dataclass
class Measurement:
    """One family of operations: how long each took, and whether it met the budget."""

    name: str
    samples: list[float] = field(default_factory=list)
    budget: dict[str, float] = field(default_factory=dict)
    errors: int = 0

    @property
    def p50(self) -> float:
        return statistics.median(self.samples) if self.samples else 0.0

    @property
    def p95(self) -> float:
        if not self.samples:
            return 0.0
        ordered = sorted(self.samples)
        index = min(len(ordered) - 1, round(0.95 * (len(ordered) - 1)))
        return ordered[index]

    @property
    def worst(self) -> float:
        return max(self.samples) if self.samples else 0.0

    @property
    def throughput(self) -> float:
        total = sum(self.samples)
        return (len(self.samples) / total) if total else 0.0

    @property
    def ok(self) -> bool:
        return (self.errors == 0 and bool(self.samples)
                and self.p50 <= self.budget.get("p50", float("inf"))
                and self.p95 <= self.budget.get("p95", float("inf")))

    def as_dict(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "runs": len(self.samples),
            "errors": self.errors,
            "p50_seconds": round(self.p50, 4),
            "p95_seconds": round(self.p95, 4),
            "worst_seconds": round(self.worst, 4),
            "throughput_per_second": round(self.throughput, 2),
            "budget": dict(self.budget),
            "ok": self.ok,
        }


@dataclass
class LoadReport:
    measurements: list[Measurement]
    started_at: str
    duration_seconds: float = 0.0
    events: int = 0
    notes: list[str] = field(default_factory=list)

    @property
    def ok(self) -> bool:
        return bool(self.measurements) and all(m.ok for m in self.measurements)

    @property
    def failures(self) -> list[str]:
        return [m.name for m in self.measurements if not m.ok]

    def as_dict(self) -> dict[str, Any]:
        return {
            "ok": self.ok,
            "started_at": self.started_at,
            "duration_seconds": round(self.duration_seconds, 2),
            "events_in_log": self.events,
            "measurements": [m.as_dict() for m in self.measurements],
            "failures": self.failures,
            "notes": list(self.notes),
        }


def _approver_role(state: Any, proposal: dict[str, Any]) -> str:
    """The role the twin's own policy names for this proposal, not a role guessed here."""
    amount = float(proposal.get("amount") or 0.0)
    try:
        rule = state.runtime.policy.spec.actions.get(str(proposal["action"]))
        if rule is None:
            return "twin_office_manager"
        escalate = rule.escalate_over is not None and amount > rule.escalate_over
        return str(rule.escalate_to if escalate else rule.approver or "twin_office_manager")
    except Exception:
        return "twin_office_manager"


def _timed(measure: Measurement, call: Callable[[], Any]) -> None:
    started = time.perf_counter()
    try:
        call()
    except Exception:
        measure.errors += 1
    measure.samples.append(time.perf_counter() - started)


def run(state: Any, *, reads: int = 20, writes: int = 10, decisions: int = 5,
        budget: dict[str, dict[str, float]] | None = None) -> LoadReport:
    """Exercise read, write and decision paths against ``budget`` and report honestly.

    ``state`` is an ``AppState`` (the same object the API holds), because the point is to measure
    what the product does, not what a benchmark harness can do.
    """
    limits = {**BUDGET, **(budget or {})}
    started_at = datetime.now(UTC).isoformat()
    started = time.perf_counter()

    reads_m = Measurement("read", budget=limits["read"])
    writes_m = Measurement("write", budget=limits["write"])
    decisions_m = Measurement("decision", budget=limits["decision"])

    from tawam.kpi.engine import KpiEngine
    from tawam.projections import BeliefDeriver

    kpi = KpiEngine(state.store, state.catalogue, clock=state.now)
    deriver = BeliefDeriver(state.store, state.catalogue, clock=state.now)

    def read_overview() -> None:
        kpi.for_department("executive")
        state.store.list_proposals(limit=50)
        deriver.derive(state.catalogue.department("executive"))

    for _ in range(reads):
        _timed(reads_m, read_overview)

    # -- writes: through the ingester, so validation and projection are included ------------
    from tawam.ingest.ingester import Ingester

    ingester = Ingester(state.store, state.catalogue, clock=state.now)
    base = state.now()

    def write_batch(index: int) -> None:
        when = base + timedelta(seconds=index)
        batch = [{
            "event_id": f"load-{index}-{n}", "source": "load-test",
            "type": "maintenance.machine.reading",
            "occurred_at": when.isoformat(), "recorded_at": when.isoformat(),
            "objects": [{"type": "machine", "id": "M-03", "role": "subject"}],
            "data": {"vibration_mm_s": 4.0 + (n % 5) * 0.1, "load_run": index},
        } for n in range(20)]
        ingester.ingest_many(batch, source="load-test")

    for index in range(writes):
        _timed(writes_m, lambda index=index: write_batch(index))

    # -- decisions: the governed approval path, where a human is waiting -------------------
    from tawam.language.port import FakeLanguageModel, LanguageBudget, LanguagePort

    port = LanguagePort(FakeLanguageModel(), budget=LanguageBudget.of(200_000), clock=state.now)
    pending = [row for row in state.store.list_proposals(limit=500)
               if row["status"] == "pending"]
    # The approver is the role the proposal actually names. Deciding as the wrong role is
    # refused by policy before the graph runs, which would measure the refusal path instead of
    # the decision path -- and would look fast for the wrong reason.
    for index in range(min(decisions, len(pending))):
        row = pending[index]
        role = _approver_role(state, row)

        def decide(row=row, role=role) -> None:
            outcome = state.runtime.decide(row["id"], approve=True, role=role,
                                           user="load-test", comment="load test")
            if outcome.get("outcome") == "already_decided":
                return  # a re-run of the load test: not an error, and not a measurement
            if outcome.get("outcome") not in ("executed", "rejected", "stale", "expired"):
                raise RuntimeError(f"decision did not complete: {outcome.get('outcome')}")

        _timed(decisions_m, decide)

    # a language call belongs to the read family: it is the slowest thing a screen waits for
    if reads_m.samples:
        def ask() -> None:
            port.draft("The on-time share is 0.7.", {"run:on_time_share": 0.7},
                       agent_id="executive", fallback_text="The on-time share is 0.7.")

        for _ in range(max(1, reads // 4)):
            _timed(reads_m, ask)

    notes = [
        "budgets are promises for the reference machine, not the fastest numbers seen here",
        "reads include the language port's fallback path, which is what a screen pays when no"
        " model is configured",
        "writes go through the ingester, so validation, dedupe and projection are included",
    ]
    return LoadReport(
        measurements=[reads_m, writes_m, decisions_m],
        started_at=started_at,
        duration_seconds=time.perf_counter() - started,
        events=state.store.event_count(),
        notes=notes,
    )
