"""The cash view over HTTP: what is held, what is committed, and what a purchase would cost.

SPDX-License-Identifier: Apache-2.0

The screen this serves exists to answer one question before a decision, and the routes are
shaped to keep it honest:

* ``GET /api/finance/cash`` — the position, with every input named and sourced;
* ``GET /api/finance/cash/impact?outflow=…`` or ``?proposal_id=…`` — the same position with that
  money committed, and the difference. The proposal form **never decides anything**;
* ``GET /api/finance/outflows`` — orders already sent that the runway must survive, kept apart
  from proposals so committed money is not counted as a question.

All three are reads. There is no route here that approves a purchase: F-603 is a view, and a
view that can execute is an approval path nobody audited.
"""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, HTTPException, Query

from tawam.kpi.cash import UnknownProposal, cash_position, project, purchase_impact
from tawam.kpi.cash import scheduled_outflows as outflows

from .deps import StateDep

router = APIRouter(tags=["finance"])


@router.get("/api/finance/cash")
def cash(st: StateDep) -> dict[str, Any]:
    """The cash position the finance KPI is computed from, with its inputs."""
    position = cash_position(st.store, as_of=st.now()).as_dict()
    position["outflows"] = outflows(st.store)
    position["statement"] = (
        "balance is the last forecast's opening balance plus payments received since; the "
        "runway divides it by the forecast's daily outflow. Nothing here is a bank feed.")
    return position


@router.get("/api/finance/cash/impact")
def impact(st: StateDep,
           outflow: float | None = Query(default=None, ge=0, le=1_000_000_000),
           proposal_id: str | None = Query(default=None)) -> dict[str, Any]:
    """What committing this money would do to projected cash. Read-only, always.

    Exactly one of ``outflow`` and ``proposal_id`` is expected; both together is a mistake the
    caller should see rather than have resolved silently in one direction.
    """
    if outflow is not None and proposal_id:
        raise HTTPException(422, {"impact": "name either an outflow or a proposal_id, not both"})
    if proposal_id:
        try:
            return purchase_impact(st.store, proposal_id, clock=st.now)
        except UnknownProposal as exc:
            raise HTTPException(404, {"proposal_id": f"{exc} is not in the twin"}) from exc
    if outflow is None:
        raise HTTPException(422, {"impact": "an outflow or a proposal_id is required"})
    projection = project(st.store, float(outflow), as_of=st.now()).as_dict()
    return {"proposal_id": None, "action": "", "computed": projection["baseline"]["known"],
            "outflow": outflow, **projection}


@router.get("/api/finance/outflows")
def committed(st: StateDep) -> dict[str, Any]:
    """Money already committed: orders sent and not yet received."""
    return outflows(st.store)
