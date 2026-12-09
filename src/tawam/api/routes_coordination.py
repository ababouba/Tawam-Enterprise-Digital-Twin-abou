"""Coordination over HTTP: claims, conflicts, and the brief a human decides (SPEC.md step 6).

SPDX-License-Identifier: Apache-2.0

Four routes, and the shape of each is an argument:

* ``POST /api/coordination/claims`` -- an agent declares what it needs. A claim is a fact
  about a plan; there is nothing to negotiate here.
* ``GET  /api/coordination/conflicts`` -- arithmetic over the claim table. No model call.
* ``POST /api/coordination/briefs`` -- build the brief for one conflict: every side simulated
  with the same seed and the same replication count.
* ``POST /api/coordination/briefs/{id}/decide`` -- the only route that records a choice, and it
  demands a named human and a reason.

A brief is never *acted on* by this module. It is built, stored, and waits.
"""

from __future__ import annotations

import json
from typing import Any

from fastapi import APIRouter, HTTPException, Query
from pydantic import AwareDatetime, Field

from tawam.runtime import coordination as co

from .deps import StateDep
from .schemas import ApiModel

router = APIRouter(tags=["coordination"])


class ClaimRequest(ApiModel):
    intention_id: str
    resource: str
    starts_at: AwareDatetime
    ends_at: AwareDatetime
    amount: float = Field(default=1.0, gt=0.0)


class BriefRequest(ApiModel):
    resource: str
    first: str = Field(description="intention id of one side of the conflict")
    second: str = Field(description="intention id of the other side")
    replications: int = Field(default=12, ge=2, le=200)
    seed: int = 20260307
    horizon_days: float = Field(default=20.0, gt=0.0, le=180.0)
    grounds: dict[str, str] = Field(default_factory=dict)


class DecisionRequest(ApiModel):
    chosen: str = Field(description="the label of the option the human chose")
    decided_by: str = Field(min_length=1)
    reason: str = Field(min_length=1)


@router.post("/api/coordination/claims", status_code=201)
def declare_claim(body: ClaimRequest, st: StateDep) -> dict[str, Any]:
    """Record a claim on a scarce thing. Idempotent for the same resource and start."""
    from tawam.contracts import Claim
    from tawam.store.base import StoreError

    try:
        stored = co.declare(st.store, Claim(
            intention_id=body.intention_id, resource=body.resource,
            starts_at=body.starts_at, ends_at=body.ends_at, amount=body.amount,
        ))
    except StoreError as exc:
        raise HTTPException(409, {"claim": str(exc)}) from exc
    return {"claim": stored, "held": len(st.store.list_claims(resource=body.resource))}


@router.get("/api/coordination/claims")
def list_claims(st: StateDep, resource: str | None = Query(default=None)) -> dict[str, Any]:
    rows = st.store.list_claims(resource=resource)
    return {"claims": rows, "count": len(rows)}


@router.delete("/api/coordination/claims/{intention_id}")
def release_claims(intention_id: str, st: StateDep) -> dict[str, Any]:
    """An intention that has ended holds nothing."""
    removed = co.release(st.store, intention_id)
    return {"released": removed, "intention_id": intention_id}


@router.get("/api/coordination/conflicts")
def list_conflicts(st: StateDep) -> dict[str, Any]:
    conflicts = co.detect_conflicts(st.store, at=st.now())
    return {
        "conflicts": [conflict.as_dict() for conflict in conflicts],
        "count": len(conflicts),
        "detected_by": "code",
        "resolution_order": list(co.PRIORITY),
    }


@router.post("/api/coordination/briefs", status_code=201)
def build_brief(body: BriefRequest, st: StateDep) -> dict[str, Any]:
    """Simulate each side of the conflict and hand the trade-off to a human."""
    from tawam.store.base import StoreError

    conflict = _find_conflict(st, body)
    try:
        brief = co.build_brief(
            st.sim, conflict, replications=body.replications, seed=body.seed,
            pretexts=body.grounds, horizon_days=body.horizon_days,
        )
    except StoreError as exc:  # pragma: no cover - the store is reachable or the app is not
        raise HTTPException(409, {"brief": str(exc)}) from exc
    payload = brief.as_dict()
    st.store.set_control(co.brief_key(conflict.resource, *conflict.parties),
                         _canonical(payload))
    return payload


def _find_conflict(st: Any, body: BriefRequest) -> co.Conflict:
    parties = {body.first, body.second}
    for conflict in co.detect_conflicts(st.store, at=st.now()):
        if conflict.resource == body.resource and set(conflict.parties) == parties:
            return conflict
    raise HTTPException(404, {
        "conflict": f"{body.first} and {body.second} make no overlapping live claims on"
                    f" {body.resource}",
        "hint": "GET /api/coordination/conflicts lists what actually overlaps",
    })


def _canonical(payload: dict[str, Any]) -> str:
    from tawam.contracts import canonical_json

    return canonical_json(payload)


@router.post("/api/coordination/briefs/decide")
def decide(body: DecisionRequest, st: StateDep, resource: str = Query(...),
           first: str = Query(...), second: str = Query(...)) -> dict[str, Any]:
    """Record the human's choice. The brief is read back, marked decided, and audited.

    Deliberately not folded into ``POST /briefs``: building a brief and deciding one are two
    different acts by two different parties, and a route that does both invites a client to
    skip the second.
    """
    key = co.brief_key(resource, first, second)
    stored = st.store.get_control(key)
    if not stored:
        raise HTTPException(404, {"brief": f"no brief stored for {key}"})
    brief = json.loads(stored)
    labels = [option["label"] for option in brief.get("options", [])]
    if body.chosen not in labels:
        raise HTTPException(422, {
            "chosen": f"{body.chosen} is not one of the options the brief offers",
            "options": labels,
        })
    brief["decided"] = True
    brief["decided_by"] = body.decided_by
    brief["chosen"] = body.chosen
    brief["reason"] = body.reason
    brief["decided_at"] = st.now().isoformat()
    st.store.set_control(key, json.dumps(brief, sort_keys=True, ensure_ascii=False))
    # The human has chosen, so the conflict is no longer open: the executive goal stops
    # being true and the office stops re-escalating the same trade-off.
    co.resolve_conflict(st.store, resource, first, second, by=body.decided_by,
                        at=st.now())
    st.store.append_audit(
        actor=body.decided_by, action="coordination.decide",
        object_ref=f"{resource}:{first}:{second}",
        detail={"chosen": body.chosen, "reason": body.reason},
        at=st.now().isoformat(),
    )
    return {"decided": True, "chosen": body.chosen, "decided_by": body.decided_by,
            "options": labels}


@router.get("/api/coordination/inbox")
def executive_inbox(st: StateDep) -> dict[str, Any]:
    """What the executive office is asked to put in front of a person, right now.

    Computed from the claim table and the stored briefs, never a second store of truth.
    Three states matter to a screen: detected with no brief, briefed but undecided, decided.
    """
    rows = co.pending_briefs(st.store, at=st.now())
    return {
        "conflicts": rows,
        "counts": {
            "detected": len(rows),
            "unbriefed": sum(1 for row in rows if not row["has_brief"]),
            "undecided": sum(1 for row in rows if row["has_brief"] and not row["decided"]),
            "decided": sum(1 for row in rows if row["decided"]),
        },
        "detected_by": "code",
        "settled_by": "human",
    }


@router.get("/api/coordination/briefs")
def get_brief(st: StateDep, resource: str = Query(...), first: str = Query(...),
              second: str = Query(...)) -> dict[str, Any]:
    stored = st.store.get_control(co.brief_key(resource, first, second))
    if not stored:
        raise HTTPException(404, {"brief": "no brief stored for that pair"})
    return json.loads(stored)
