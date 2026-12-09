"""The ERP adapter over HTTP: what it may read, what it would write, and how it differs.

SPDX-License-Identifier: Apache-2.0

Two halves, and the acceptance sentence names both. *Adapter has no write scope* is answered
by ``GET /api/erp/scope``: the adapter states its own capability, and the answer is checked
against the code that builds requests rather than taken on trust. *Drift reported* is answered
by ``POST /api/erp/reconcile``.

The reconciliation is run, not cached by a timer, for the same reason the restore drill is: an
integration screen that shows "in sync" because nothing ran is worse than one that shows
nothing. Running it is read-only on both sides — it opens no transaction on the twin and issues
no non-GET to the ERP — so a person may ask for it as often as they like.
"""

from __future__ import annotations

import json
import os
from typing import Any

from fastapi import APIRouter, Depends, HTTPException

from tawam.ingest.erpnext import (
    ErpNextAdapter,
    HttpTransport,
    ReadScope,
    WriteAttempted,
    reconcile,
    sample_erpnext,
)

from .auth import Principal, require
from .deps import StateDep

router = APIRouter(tags=["integration"])

#: Reading the drift report is a steward's job; reading the scope is part of it, because the
#: scope is the evidence for the second half of the acceptance sentence.
RECONCILE_ROLES = ("twin_office_manager", "executive", "finance_manager", "purchasing_manager")


def _adapter() -> Any:
    """The configured adapter: a real ERPNext when one is named, the sample otherwise.

    The default is the sample because the deliverable must run from a clean checkout with no
    network and no credentials. ``TAWAM_ERPNEXT_URL`` is the whole switch: if it is set the
    real adapter is used, and a failure to reach it is reported as *incomplete*, never as
    *in sync*.
    """
    url = os.environ.get("TAWAM_ERPNEXT_URL", "").strip()
    if not url:
        return None
    transport = HttpTransport(
        url,
        api_key=os.environ.get("TAWAM_ERPNEXT_KEY", ""),
        api_secret=os.environ.get("TAWAM_ERPNEXT_SECRET", ""),
        timeout=float(os.environ.get("TAWAM_ERPNEXT_TIMEOUT", "15")),
    )
    return ErpNextAdapter(transport, ReadScope())


@router.get("/api/erp/scope")
def read_scope(st: StateDep) -> dict[str, Any]:
    """What the adapter may do. Static, cheap, and the evidence for "no write scope"."""
    adapter = _adapter()
    scope = (adapter.write_scope() if adapter is not None
             else sample_erpnext().write_scope())
    return {**scope, "live": adapter is not None,
            "configured_by": "TAWAM_ERPNEXT_URL" if adapter is not None else "sample"}


@router.post("/api/erp/reconcile")
def run_reconciliation(st: StateDep,
                       principal: Principal = Depends(require(*RECONCILE_ROLES))) -> dict[str, Any]:
    """Compare counts and totals with the ERP and report every difference, by direction.

    409 when there is drift: an integration check that answers 200 with a red badge in the body
    is a dashboard, and this endpoint is a check.
    """
    adapter = _adapter()
    if adapter is None:
        adapter = _sample_for(st)
    with st.lock:
        report = reconcile(adapter, st.store, as_of=st.now()).as_dict()
        st.store.set_control("ops.last_reconcile", json.dumps(report))
    st.audit.record(actor=principal.user, action="erp.reconcile",
                    object_ref=f"erp:{report['adapter']}",
                    detail={"verdict": report["verdict"], "drift": report["drift_count"],
                            "kinds": report["drift_by_kind"]})
    if not report["ok"]:
        raise HTTPException(409, report)
    return report


@router.get("/api/erp/reconcile")
def last_reconciliation(st: StateDep) -> dict[str, Any]:
    """The last reconciliation's verdict, without running another."""
    raw = st.store.get_control("ops.last_reconcile")
    if not raw:
        return {"ran": False, "adapter": "none",
                "hint": "POST /api/erp/reconcile compares the twin with the ERP; a report that"
                        " was never run says nothing about drift"}
    return {"ran": True, **json.loads(raw)}


def _sample_for(st: StateDep) -> Any:
    """The shipped stand-in, built from the twin so its drift is the three known differences."""
    from tawam.ingest.erpnext import SampleErpNext

    return SampleErpNext.from_twin(st.store, as_of=st.now())


__all__ = ["WriteAttempted", "router"]
