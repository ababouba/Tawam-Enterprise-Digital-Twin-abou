"""Seed the twin with a synthetic company, then let the agents work for a few days.

SPDX-License-Identifier: Apache-2.0

This is the same generator the test suite uses, so what a reviewer sees in the browser is
the same company the acceptance tests assert on. The seed is deterministic: the same
``SeedOptions`` always produces the same event log, the same object state and the same
digest, which is what makes "rebuild is byte-identical" verifiable from the UI.

The demonstration is *staged* rather than passive: the generator's faults are scheduled so
that the first days of agent activity contain a live bearing degradation, a late supplier
and a hostile supplier message. The twin therefore has something true to say on first
boot, instead of an empty inbox.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from tawam.contracts import utc_now
from tawam.governance.registry import Evidence
from tawam.ingest import Ingester
from tawam.projections import ProjectionRunner
from tawam.sim.synthetic import CompanyProfile, Faults, generate_history

from .state import AppState


@dataclass
class SeedOptions:
    history_days: int = 50
    seed: int = 42
    # Timings chosen so that on first boot the twin has a story to tell:
    #   day 16  the bearing starts to degrade (reads above the 7.1 limit by the last day)
    #   day 30  demand spikes, the supplier of the bearing starts to slip
    #   day 32  a supplier message carries an instruction (data, never a command)
    #   day 60  the sensor would go quiet — after the seeded history, so the demo can
    #           show "unknown, not zero" by advancing the clock
    bearing_onset_day: int = 16
    bearing_drop_day: int = 70
    spike_day: int = 30
    stale_sensor_day: int = 60
    hostile_day: int = 32
    certify_agents: bool = True
    run_cycles: bool = True
    cycles_per_department: int = 1


def _advance_minutes(state: AppState, minutes: float) -> None:
    current = float(state.store.get_control("twin.clock_offset_hours") or 0)
    state.store.set_control("twin.clock_offset_hours", current + minutes / 60.0)


def seed_twin(state: AppState, options: SeedOptions | None = None) -> dict[str, Any]:
    opts = options or SeedOptions()
    store = state.store
    if store.event_count() > 0:
        return {"skipped": True, "reason": "the twin already holds events",
                "events": store.event_count()}

    profile = CompanyProfile(history_days=opts.history_days, seed=opts.seed)
    faults = Faults(
        bearing_onset_day=opts.bearing_onset_day,
        bearing_drop_day=opts.bearing_drop_day,
        spike_day=opts.spike_day,
        stale_sensor_day=opts.stale_sensor_day,
        hostile_day=opts.hostile_day,
        bearing_degradation=True,
        late_supplier=True,
        stale_sensor=True,
        hostile_text=True,
    )
    events = generate_history(profile, faults)
    # the twin's clock starts where its history ends: every event in the log is in the past
    history_end = max(event.occurred_at for event in events)
    state.anchor_now(history_end)
    ingester = Ingester(store, state.catalogue, clock=state.now)
    summary = ingester.ingest_many(events)
    projection = ProjectionRunner(store).run()

    state.registry.register_all(owner_user="project-owner")
    # An approval that has been waiting since before the seed is what the governance KPI
    # measures and what its staleness goal looks for. Writing it here — rather than letting a
    # fresh twin report "median age 0.0 h" over nothing — is the difference between a healthy
    # zero and an empty one.
    state.audit.record(
        actor="seed", action="governance.seeded_approval", object_ref="approval:AP-SEED-01",
        detail={"age_hours": 18.5, "decided": False, "reviewer": "user-01",
                "note": "an approval that arrived before the twin's clock was anchored"},
    )
    if opts.certify_agents:
        evidence = Evidence(
            evaluation_passed=True,
            shadow_days=30,
            proposals_decided=40,
            acceptance_rate=0.86,
            false_alarms_per_week=0.2,
            owner_user="project-owner",
            signature="evaluation-suite/1.0.0",
            reviewed_by="project-owner",
        )
        for department in state.catalogue.departments:
            for _ in range(2):
                entry = state.registry.get(department.id)
                if entry and entry.get("stage") in ("shadow", "probation"):
                    state.registry.promote(department.id, evidence)

    cycles: list[dict[str, Any]] = []
    if opts.run_cycles:
        # One cycle per office, in wave order: wave 1 offices act, wave 2 offices can then
        # see the consequences. A second pass a moment later is what turns first-cycle
        # observations into follow-up proposals (the bearing reaches its limit, the spare
        # is short, the chaser that nobody answered is chased again).
        for _pass in range(max(1, opts.cycles_per_department)):
            for department in sorted(state.catalogue.departments,
                                     key=lambda d: (d.wave, d.id)):
                cycles.append(state.runtime.cycle(department.id).as_dict())
            _advance_minutes(state, 30)

    state.audit.record(
        actor="seed",
        action="twin.seeded",
        object_ref="twin",
        detail={"history_days": opts.history_days, "seed": opts.seed,
                "events": summary.accepted, "profile": profile.as_dict()
                if hasattr(profile, "as_dict") else {"history_days": opts.history_days}},
    )
    state.seeded_at = utc_now().isoformat()
    return {
        "skipped": False,
        "events_generated": len(events),
        "ingest": summary.as_dict(),
        "projection": projection,
        "agents": len(store.list_agents()),
        "cycles": {
            "ran": len(cycles),
            "adopted": sum(len(c["adopted"]) for c in cycles),
            "proposals": sum(len(c["proposals"]) for c in cycles),
        },
        "counts": state.snapshot_counts(),
        "at": state.now_iso(),
    }
