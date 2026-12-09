"""Operating the twin over HTTP: restore drill, retention plan, load budget (F-1101).

SPDX-License-Identifier: Apache-2.0

Three read-mostly routes, and one rule that shapes all of them: **an operations screen may not
report success it has not measured.** The drill runs a real backup and a real comparison and can
answer 409; retention reports what is held and says in the payload that it deletes nothing; the
load test answers 409 when a budget is missed, because a load test that always returns 200 is a
dashboard, not a check.

The drill and the load test are expensive to run, so they are not on a timer here: a person or a
CI job asks for them. What is cheap -- the last drill's verdict -- is cached in the control table
so a screen can show "last restored: ..." without triggering one.
"""

from __future__ import annotations

import json
from typing import Any

from fastapi import APIRouter, HTTPException, Query
from pydantic import Field

from .deps import StateDep
from .schemas import ApiModel

router = APIRouter(tags=["operations"])

#: Where the last drill's verdict is kept. A screen reads this; only a drill writes it.
LAST_DRILL = "ops.last_drill"


class DrillRequest(ApiModel):
    keep_copy: bool = Field(default=False, description="keep the restored copy for inspection")


@router.post("/api/ops/drill")
def run_drill(body: DrillRequest, st: StateDep) -> dict[str, Any]:
    """Back up, restore into a scratch file, compare, and record the verdict.

    The source is the twin's own database and it is opened read-only: a drill must never be able
    to damage what it is checking. The response is 409 when any comparison disagrees, because a
    drill that passes by not looking is the failure mode this whole feature exists to prevent.
    """
    from pathlib import Path

    from tawam.ops.backup import restore_drill

    database = getattr(st.store, "path", "")
    if not database or not Path(str(database)).exists():
        raise HTTPException(409, {
            "drill": "this backend has no file to back up; run the drill with pg_dump or"
                     " against a SQLite deployment",
            "backend": getattr(st.store, "backend", "unknown"),
        })
    report = restore_drill(database, keep=body.keep_copy).as_dict()
    st.store.set_control(LAST_DRILL, json.dumps(
        {"at": st.now().isoformat(), "ok": report["ok"], "checks": len(report["checks"]),
         "failures": report["failures"], "backup": report["backup"]}, sort_keys=True))
    st.audit.record(actor="operator", action="ops.drill",
                    object_ref=f"twin:{st.store.backend}",
                    detail={"ok": report["ok"], "checks": len(report["checks"]),
                            "failures": [check["name"] for check in report["failures"]]})
    if not report["ok"]:
        raise HTTPException(409, report)
    return report


@router.get("/api/ops/drill")
def last_drill(st: StateDep) -> dict[str, Any]:
    """The last drill's verdict, without running a new one."""
    raw = st.store.get_control(LAST_DRILL)
    if not raw:
        return {"ran": False, "drill": "restore",
                "hint": "POST /api/ops/drill runs one; a backup that has never been restored"
                        " is a guess"}
    return {"ran": True, **json.loads(raw)}


@router.get("/api/ops/retention")
def retention_plan(st: StateDep, restricted_days: int | None = Query(default=None, ge=1),
                   confidential_days: int | None = Query(default=None, ge=1),
                   normal_days: int | None = Query(default=None, ge=1)) -> dict[str, Any]:
    """What is held per data class and what is due. Reads only; states what it cannot do."""
    from tawam.ops import retention

    overrides: dict[str, int] = {}
    for name, value in (("restricted", restricted_days), ("confidential", confidential_days),
                        ("normal", normal_days)):
        if value is not None:
            overrides[name] = value
    plan = retention.plan(st.store, catalogue=st.catalogue, as_of=st.now(),
                          retention_days=overrides or None)
    return plan.as_dict()


@router.post("/api/ops/retention/pseudonymise")
def pseudonymise(body: dict[str, Any], st: StateDep) -> dict[str, Any]:
    """Clear an actor reference from live state; requires a named reviewer.

    Deliberately a POST with a reason and not a query parameter: forgetting who someone was is a
    decision with a paper trail, not a toggle.
    """
    from tawam.ops import retention

    actor_ref = str(body.get("actor_ref") or "")
    reviewed_by = str(body.get("reviewed_by") or "")
    if not actor_ref or not reviewed_by:
        raise HTTPException(422, {"pseudonymise": "actor_ref and reviewed_by are both required"})
    try:
        result = retention.pseudonymise_actor(st.store, actor_ref, reviewed_by=reviewed_by,
                                              reason=str(body.get("reason") or ""))
    except ValueError as exc:
        raise HTTPException(422, {"pseudonymise": str(exc)}) from exc
    return result


@router.post("/api/ops/loadtest")
def run_loadtest(st: StateDep, reads: int = Query(default=10, ge=1, le=200),
                 writes: int = Query(default=5, ge=0, le=100),
                 decisions: int = Query(default=3, ge=0, le=50)) -> dict[str, Any]:
    """Measure the three paths against the shipped budget; 409 when a budget is missed."""
    from tawam.ops import loadtest

    report = loadtest.run(st, reads=reads, writes=writes, decisions=decisions).as_dict()
    st.audit.record(actor="operator", action="ops.loadtest", object_ref="twin",
                    detail={"ok": report["ok"], "failures": report["failures"]})
    if not report["ok"]:
        raise HTTPException(409, report)
    return report
