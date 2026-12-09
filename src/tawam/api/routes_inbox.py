"""The inbox: what needs a person, why, and what happens when they decide.

SPDX-License-Identifier: Apache-2.0

A reviewer must be able to answer five questions before approving, and the API must be
able to answer all five from stored facts:

1. *What exactly will happen?* — the action, its parameters, and the amount, computed by
   code from the twin's own item state (`amount_basis`).
2. *Why now?* — the goal, the belief that triggered it, and the belief's age and source.
3. *What did the twin predict?* — the simulation run behind the proposal, with intervals
   and a verdict, or an explicit "no run attached".
4. *What if I do nothing?* — the same run's counterfactual, and the deadline after which
   the proposal expires on its own.
5. *Is this the same proposal I was shown?* — the hash, re-derived server-side at decision
   time; a mismatch refuses the decision.
"""

from __future__ import annotations

from datetime import timedelta
from typing import Any

from fastapi import APIRouter, HTTPException, Query, Request

from tawam.store.base import parse_iso

from .auth import principal_from_header
from .deps import state
from .schemas import DecisionRequest

router = APIRouter(tags=["inbox"])


def _age_hours(created: str | None, now) -> float | None:
    at = parse_iso(created)
    if at is None:
        return None
    return round((now - at).total_seconds() / 3600.0, 2)


def _brief(st: Any, row: dict[str, Any]) -> dict[str, Any]:
    """The proposal as a reviewer sees it: everything they need, nothing they must trust."""
    now = st.now()
    action = row["action"]
    try:
        rule = st.catalogue.action_rule(action)
        approver = rule.approver
        max_level = rule.max_level
        reversible = rule.reversible
        forbidden = action in st.catalogue.policy.forbidden
    except KeyError:
        approver, max_level, reversible, forbidden = None, "A0", False, False

    department = st.catalogue.department_for_action(action) if hasattr(
        st.catalogue, "department_for_action") else None
    reason = row.get("reason") or {}
    proposal_hash = row.get("proposal_hash")
    if not proposal_hash:
        from tawam.contracts import sha256_of

        proposal_hash = sha256_of({"action": action, "params": row.get("params") or {},
                                   "amount": row.get("amount") or 0})
    expires = row.get("expires_at")
    expires_at = parse_iso(expires)
    if expires_at is None:
        created = parse_iso(row.get("created_at"))
        if created is not None:
            expires_at = created + timedelta(hours=48)
    return {
        "id": row["id"],
        "action": action,
        "agent_id": row.get("agent_id"),
        "department": department,
        "params": row.get("params") or {},
        "amount": row.get("amount") or 0,
        "status": row.get("status"),
        "outcome": row.get("outcome"),
        "reason": reason,
        "proposal_hash": proposal_hash,
        "created_at": row.get("created_at"),
        "age_hours": _age_hours(row.get("created_at"), now),
        "expires_at": expires_at.isoformat() if expires_at else None,
        "hours_left": (round((expires_at - now).total_seconds() / 3600.0, 2)
                       if expires_at else None),
        "approver_role": approver,
        "max_level": max_level,
        "reversible": reversible,
        "forbidden": forbidden,
        "intention_id": row.get("intention_id"),
        "sim_run_id": reason.get("sim_run_id"),
        "external_ref": row.get("external_ref"),
        "approval": st.store.get_approval(row["id"]),
        "beliefs": _cited_beliefs(st, reason),
    }


def _cited_beliefs(st: Any, reason: dict[str, Any]) -> list[dict[str, Any]]:
    """The beliefs a proposal was derived from, with their freshness at this instant."""
    wanted = reason.get("beliefs") or reason.get("because") or []
    if isinstance(wanted, dict):
        wanted = [wanted]
    out: list[dict[str, Any]] = []
    now = st.now()
    for item in wanted[:12] if isinstance(wanted, list) else []:
        if not isinstance(item, dict):
            continue
        subject = item.get("subject")
        name = item.get("name")
        rows = [b for b in st.store.list_beliefs(item.get("agent_id") or reason.get("agent_id")
                                                 or "")
                if b["subject"] == subject and b["name"] == name]
        if not rows:
            continue
        belief = rows[0]
        as_of = parse_iso(belief.get("as_of"))
        ttl = belief.get("ttl_seconds") or 0
        age = (now - as_of).total_seconds() if as_of else None
        out.append({
            "subject": subject,
            "name": name,
            "value": belief.get("value"),
            "source": belief.get("source"),
            "as_of": belief.get("as_of"),
            "age_seconds": round(age, 1) if age is not None else None,
            "stale": bool(age is not None and ttl and age > ttl),
        })
    return out


@router.get("/api/inbox")
def inbox(request: Request, status_filter: str = Query(default="pending", alias="status")
          ) -> dict[str, Any]:
    st = state(request)
    wanted = None if status_filter in ("all", "") else status_filter
    rows = st.store.list_proposals(status=wanted, limit=200)
    briefs = [_brief(st, row) for row in rows]
    counts: dict[str, int] = {}
    for row in st.store.list_proposals(limit=2000):
        counts[row["status"]] = counts.get(row["status"], 0) + 1
    return {
        "proposals": briefs,
        "counts": counts,
        "at": st.now_iso(),
        "global_kill_switch": st.kill.global_engaged(),
    }


@router.get("/api/inbox/{proposal_id}")
def proposal_detail(request: Request, proposal_id: str) -> dict[str, Any]:
    st = state(request)
    row = st.store.get_proposal(proposal_id)
    if row is None:
        raise HTTPException(404, f"unknown proposal {proposal_id!r}")
    brief = _brief(st, row)
    intention = st.store.get_intention(row["intention_id"]) if row.get("intention_id") else None
    brief["intention"] = (
        {
            "id": intention.id,
            "goal_id": intention.goal_id,
            "subject": intention.subject,
            "state": intention.state,
            "plan_id": intention.plan_id,
            "step": intention.step,
            "detail": intention.detail,
        }
        if intention else None
    )
    if brief.get("sim_run_id"):
        brief["simulation"] = st.store.get_sim_run(brief["sim_run_id"])
    else:
        brief["simulation"] = None
    # the same action, seen through the policy, at the level the agent holds right now
    level = st.level_of(row.get("agent_id") or "")
    decision = st.runtime.policy.decide(row["action"], level, row.get("amount") or 0)
    brief["policy"] = {
        "outcome": decision.outcome.value,
        "level": decision.effective_level,
        "reason": decision.reason,
        "requires_role": decision.approver_role,
    }
    brief["audit"] = [r for r in st.store.audit_rows(limit=400)
                      if r.get("object_ref") == f"proposal:{proposal_id}"][:20]
    return brief


@router.post("/api/inbox/{proposal_id}/decide")
def decide(request: Request, proposal_id: str, body: DecisionRequest) -> dict[str, Any]:
    """Approve or reject. The role is taken from the signed token, never from the body."""
    st = state(request)
    principal = principal_from_header(request.headers.get("authorization"))
    if not principal.authenticated:
        raise HTTPException(401, "sign in as a persona to decide a proposal")
    role = principal.roles[0] if principal.roles else ""
    # Choose the role the rule actually asks for, when the persona holds it. Service actions
    # such as sending a reminder have no approver in the catalogue; for those the reviewer's
    # first role is the honest answer, and the revision they were shown is the check that
    # matters. Picking the wrong one here used to turn "*you* may do this" into "wrong role".
    stored = st.store.get_proposal(proposal_id) or {}
    try:
        needed = st.catalogue.action_rule(str(stored.get("action", ""))).approver
    except KeyError:
        needed = None
    if needed:
        if needed in principal.roles:
            role = needed
    elif "twin_office_manager" in principal.roles:
        # The twin office is accountable for the whole twin; when a proposal has no approver
        # in the catalogue, it signs as oversight rather than as an operational manager.
        role = "twin_office_manager"
    if body.role:
        if body.role not in principal.roles:
            raise HTTPException(403, f"you do not hold the role {body.role!r}")
        role = body.role

    with st.lock:
        outcome = st.runtime.decide(
            proposal_id,
            approve=body.approve,
            role=role,
            user=principal.user,
            proposal_hash=body.proposal_hash,
            comment=body.note,
        )
    st.bus.publish("approval", {"proposal_id": proposal_id, "outcome": outcome.get("outcome"),
                                "by": principal.user, "approve": body.approve})
    row = st.store.get_proposal(proposal_id)
    return {"outcome": outcome.get("outcome"), "detail": outcome,
            "proposal": _brief(st, row) if row else None}


@router.post("/api/inbox/{proposal_id}/revalidate")
def revalidate(request: Request, proposal_id: str) -> dict[str, Any]:
    """Re-run the proposal's preconditions against the twin *now*, without deciding.

    This is what a careful reviewer does before the coffee-break decision: the world may
    have moved since the proposal was written, and the API should say so plainly instead
    of surfacing `stale` at execution time.
    """
    st = state(request)
    row = st.store.get_proposal(proposal_id)
    if row is None:
        raise HTTPException(404, f"unknown proposal {proposal_id!r}")
    intention = st.store.get_intention(row["intention_id"]) if row.get("intention_id") else None
    checks: list[dict[str, Any]] = []
    if intention is not None:
        base = _belief_base(st.store.list_beliefs(row.get("agent_id") or ""))
        agent = st.runtime.agent(row.get("agent_id") or "")
        plan = next((p for p in agent.plans if p.id == intention.plan_id), None)
        for condition in (plan.context if plan else ()):
            now = st.now()
            belief = base.get(intention.subject, condition[0], now)
            value = belief.value if belief is not None else None
            ok = _compare(value, condition[1], condition[2])
            checks.append({"belief": condition[0], "op": condition[1], "expected": condition[2],
                           "value": value, "holds": ok})
    from tawam.contracts import sha256_of

    fresh_hash = row.get("proposal_hash") or sha256_of(
        {"action": row["action"], "params": row.get("params") or {},
         "amount": row.get("amount") or 0})
    return {
        "proposal_id": proposal_id,
        "checks": checks,
        "still_holds": all(c["holds"] for c in checks) if checks else None,
        "hash": fresh_hash,
        "expires_at": _brief(st, row)["expires_at"],
        "at": st.now_iso(),
    }


def _belief_base(rows: list[dict[str, Any]]):
    from tawam.bdi.engine import BeliefBase
    from tawam.contracts import Belief

    base = BeliefBase()
    for row in rows:
        try:
            base.revise(Belief(
                subject=row["subject"],
                name=row["name"],
                value=row["value"],
                as_of=parse_iso(row["as_of"]),
                ttl_seconds=int(row.get("ttl_seconds") or 3600),
                source=row.get("source") or "unknown",
                confidence=float(row.get("confidence") or 1.0),
            ))
        except Exception:  # noqa: S112 - a malformed stored row must not break a reader
            continue
    return base


def _compare(value: Any, op: str, expected: Any) -> bool | None:
    if value is None:
        return None
    try:
        left, right = float(value), float(expected)
    except (TypeError, ValueError):
        left, right = value, expected
    try:
        return {
            "==": left == right, "!=": left != right,
            ">": left > right, ">=": left >= right,
            "<": left < right, "<=": left <= right,
        }[op]
    except KeyError:
        return None


@router.get("/api/audit")
def audit(request: Request, limit: int = Query(default=100, ge=1, le=1000)) -> dict[str, Any]:
    st = state(request)
    report = st.audit.verify()
    return {"rows": st.store.audit_rows(limit=limit), "verification": report.as_dict()}


@router.get("/api/outbox")
def outbox(request: Request) -> dict[str, Any]:
    st = state(request)
    return {"entries": st.store.outbox_pending(limit=200)}
