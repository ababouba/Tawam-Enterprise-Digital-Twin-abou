"""Agents: the eighteen offices, their autonomy, their commitments and their scorecards.

SPDX-License-Identifier: Apache-2.0

An agent is never described by adjectives here. Every field is a stored fact: stage and
level from the registry, live intentions from the intention table, proposals from the
proposal table, gaps from the capability-gap log. The screen can therefore be trusted in
an audit.
"""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Request

from tawam.governance.registry import Evidence, PromotionRefused, scorecards

from .auth import Principal, PrincipalDep, require
from .deps import state
from .schemas import KillSwitchRequest, PromoteRequest, SuspendRequest

router = APIRouter(tags=["agents"])

GOVERNANCE_ROLES = ("twin_office_manager",)


def _agent_card(st: Any, department: Any) -> dict[str, Any]:
    entry = st.registry.get(department.id) or {}
    live = st.store.list_intentions(agent_id=department.id, live_only=True, limit=500)
    proposals = st.store.list_proposals(limit=1000)
    mine = [p for p in proposals if p.get("agent_id") == department.id]
    return {
        "id": department.id,
        "name": department.name.model_dump(),
        "mission": department.mission.model_dump(),
        "zone": department.zone,
        "wave": department.wave,
        "origin": department.origin,
        "data_class": department.data_class,
        "units": [u.model_dump() for u in department.units],
        "level": st.level_of(department.id),
        "stage": entry.get("stage", "unregistered"),
        "version": entry.get("version"),
        "owner_user": entry.get("owner_user"),
        "suspended": bool(entry.get("suspended")),
        "suspension_reason": entry.get("reason"),
        "goals": [
            {
                "id": goal.id,
                "name": goal.name.model_dump(),
                "kind": goal.kind,
                "priority": goal.priority,
                "when": [list(c) for c in goal.when],
                "satisfied_when": [list(c) for c in goal.satisfied_when],
            }
            for goal in department.goals
        ],
        "plans": [
            {
                "id": plan.id,
                "goal": plan.goal,
                "preference": plan.preference,
                "context": [list(c) for c in plan.context],
                "steps": [{"action": step.action, "params": step.params} for step in plan.steps],
            }
            for plan in department.plans
        ],
        "beliefs_declared": [
            {"scope": b.scope, "name": b.name, "type": b.type, "ttl_seconds": b.ttl_seconds}
            for b in department.beliefs
        ],
        "kpis": [{"id": k.id, "name": k.name.model_dump(), "better": k.better}
                 for k in department.kpis],
        "emits": list(department.emits),
        "consumes": list(department.consumes),
        "live_intentions": [
            {
                "id": row.id,
                "goal_id": row.goal_id,
                "subject": row.subject,
                "state": row.state,
                "step": row.step,
                "plan_id": row.plan_id,
                "version": row.version,
                "updated_at": row.updated_at,
                "detail": row.detail,
            }
            for row in live
        ],
        "counts": {
            "proposals": len(mine),
            "pending": sum(1 for p in mine if p["status"] == "pending"),
            "executed": sum(1 for p in mine if p["status"] == "executed"),
            "rejected": sum(1 for p in mine if p["status"] == "rejected"),
            "gaps": sum(1 for g in st.store.list_gaps(limit=2000)
                        if g["agent_id"] == department.id),
        },
    }


@router.get("/api/agents")
def agents(request: Request) -> dict[str, Any]:
    st = state(request)
    cards = [_agent_card(st, dept) for dept in st.catalogue.departments]
    return {
        "agents": cards,
        "scorecards": [card.as_dict() for card in scorecards(st.store)],
        "zones": sorted({c["zone"] for c in cards}),
    }


@router.get("/api/agents/{agent_id}")
def agent(request: Request, agent_id: str) -> dict[str, Any]:
    st = state(request)
    if not st.catalogue.has_department(agent_id):
        raise HTTPException(404, f"unknown agent {agent_id!r}")
    dept = st.catalogue.department(agent_id)
    card = _agent_card(st, dept)
    card["beliefs"] = list(st.store.list_beliefs(agent_id))[:400]
    card["gaps"] = [g for g in st.store.list_gaps(limit=2000) if g["agent_id"] == agent_id][:50]
    card["history"] = [
        {
            "id": row.id,
            "goal_id": row.goal_id,
            "subject": row.subject,
            "state": row.state,
            "plan_id": row.plan_id,
            "updated_at": row.updated_at,
        }
        for row in st.store.list_intentions(agent_id=agent_id, limit=200)
    ]
    card["proposals"] = [p for p in st.store.list_proposals(limit=1000)
                         if p.get("agent_id") == agent_id][:50]
    return card


@router.get("/api/agents/{agent_id}/beliefs")
def beliefs(request: Request, agent_id: str) -> dict[str, Any]:
    st = state(request)
    if not st.catalogue.has_department(agent_id):
        raise HTTPException(404, f"unknown agent {agent_id!r}")
    return {"agent_id": agent_id, "beliefs": st.store.list_beliefs(agent_id),
            "at": st.now_iso()}


# -- governance --------------------------------------------------------------
@router.post("/api/agents/{agent_id}/promote")
def promote(request: Request, agent_id: str, body: PromoteRequest,
            principal: Principal = Depends(require(*GOVERNANCE_ROLES))) -> dict[str, Any]:
    """Promotion is evidence-gated and never self-approved. Refusals are 409, not 500."""
    st = state(request)
    if not st.catalogue.has_department(agent_id):
        raise HTTPException(404, f"unknown agent {agent_id!r}")
    evidence = Evidence(
        evaluation_passed=body.evaluation_passed,
        shadow_days=body.shadow_days,
        proposals_decided=body.proposals_decided,
        acceptance_rate=body.acceptance_rate,
        false_alarms_per_week=body.false_alarms_per_week,
        owner_user=body.owner_user or principal.user,
        signature=body.signature,
        reviewed_by=body.reviewed_by or principal.user,
    )
    with st.lock:
        try:
            entry = st.registry.promote(agent_id, evidence, actor=principal.user)
        except PromotionRefused as exc:
            st.audit.record(actor=principal.user, action="agent.promotion.refused",
                            object_ref=f"agent:{agent_id}", detail={"reason": str(exc)})
            raise HTTPException(409, str(exc)) from exc
    st.audit.record(actor=principal.user, action="agent.promoted",
                    object_ref=f"agent:{agent_id}",
                    detail={"stage": entry.get("stage"), "level": entry.get("level")})
    st.bus.publish("agent", {"agent_id": agent_id, "stage": entry.get("stage"),
                             "level": entry.get("level")})
    return {"agent": _agent_card(st, st.catalogue.department(agent_id))}


@router.post("/api/agents/{agent_id}/suspend")
def suspend(request: Request, agent_id: str, body: SuspendRequest,
            principal: Principal = Depends(require(*GOVERNANCE_ROLES))) -> dict[str, Any]:
    st = state(request)
    if not st.catalogue.has_department(agent_id):
        raise HTTPException(404, f"unknown agent {agent_id!r}")
    with st.lock:
        entry = st.registry.suspend(agent_id, body.reason, actor=principal.user)
    st.bus.publish("agent", {"agent_id": agent_id, "stage": entry.get("stage"),
                             "suspended": True})
    return {"agent": _agent_card(st, st.catalogue.department(agent_id))}


@router.post("/api/agents/{agent_id}/reinstate")
def reinstate(request: Request, agent_id: str,
              principal: Principal = Depends(require(*GOVERNANCE_ROLES))) -> dict[str, Any]:
    st = state(request)
    if not st.catalogue.has_department(agent_id):
        raise HTTPException(404, f"unknown agent {agent_id!r}")
    with st.lock:
        entry = st.registry.reinstate(agent_id, reviewed_by=principal.user,
                                      actor=principal.user)
    st.bus.publish("agent", {"agent_id": agent_id, "stage": entry.get("stage")})
    return {"agent": _agent_card(st, st.catalogue.department(agent_id))}


@router.post("/api/kill-switch")
def kill_switch(request: Request, parsed: KillSwitchRequest,
                principal: PrincipalDep) -> dict[str, Any]:
    """The one control that must never depend on an agent cooperating."""
    st = state(request)
    require(*GOVERNANCE_ROLES)(principal)
    if parsed.engaged:
        st.kill.engage_global(parsed.reason, principal.user)
    else:
        st.kill.disengage_global(principal.user)
    st.bus.publish("control", {"global_kill_switch": parsed.engaged,
                               "reason": parsed.reason, "by": principal.user})
    return {"global_kill_switch": st.kill.global_engaged(), "by": principal.user}
