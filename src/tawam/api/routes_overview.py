"""Overview: the state of the company as one screen can hold it.

SPDX-License-Identifier: Apache-2.0

Everything here is derived. The numbers come from object state, beliefs, proposals and the
event log; the "since" figure compares the twin now with the twin at the end of the
previous day's last event, so a screenshot can never claim motion the log does not show.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import Any

from fastapi import APIRouter, HTTPException, Query, Request

from tawam.kpi.engine import KpiEngine
from tawam.store.base import parse_iso

from .auth import principal_from_header
from .deps import state

router = APIRouter(tags=["overview"])

OPEN_ORDER_STATES = ("booked", "released", "in_production", "shipped")


def _iso(dt: datetime) -> str:
    return dt.astimezone(UTC).isoformat().replace("+00:00", "Z")


@router.get("/health")
def health(request: Request) -> dict[str, Any]:
    st = state(request)
    return {
        "status": "ok",
        "twin": "tawam",
        "catalogue_version": st.catalogue.version,
        "catalogue_hash": st.runtime.catalogue_hash(),
        "model_version": st.sim.parameters.version
        if hasattr(st.sim.parameters, "version")
        else "order-to-cash",
        "events": st.store.event_count(),
        "clock": st.now_iso(),
        "database": type(st.store).__name__,
        "demo": st.demo,
    }


@router.get("/api/personas")
def personas(request: Request) -> dict[str, Any]:
    """The demo's cast. Empty when the demo is off: a real deployment has its own SSO."""
    from .auth import PERSONAS

    st = state(request)
    if not st.demo:
        return {"personas": [], "demo": False}
    return {
        "demo": True,
        "personas": [
            {"id": pid, "name": p["name"], "title": p["title"], "roles": p["roles"]}
            for pid, p in PERSONAS.items()
        ],
    }


@router.post("/api/personas/token")
def persona_token(request: Request, persona: str, tenant: str = "default") -> dict[str, Any]:
    """Mint a signed token for a demo persona. Never available outside demo mode."""
    from .auth import PERSONAS, token_for

    st = state(request)
    if not st.demo:
        raise HTTPException(404, "personas are only available in demo mode")
    if persona not in PERSONAS:
        raise HTTPException(404, f"unknown persona {persona!r}")
    # Signing in is allowed while the kill switch is engaged — acting is not — but the reader
    # of the token is told, so the next screen does not have to guess why nothing happens.
    return {
        "persona": persona,
        "token": token_for(persona, tenant=tenant),
        "kill_switch": bool(st.store.get_control("kill_switch.global")),
    }


@router.get("/api/session")
def session(request: Request) -> dict[str, Any]:
    """Who am I, and what am I allowed to decide? Read from the signed token only."""
    principal = principal_from_header(request.headers.get("authorization"))
    st = state(request)
    roles = sorted({rule.approver for rule in st.catalogue.policy.actions.values()
                    if rule.approver}) if hasattr(st.catalogue.policy, "actions") else []
    # The permission matrix is a fact about the catalogue, so the catalogue is the source.
    # Every action is listed with its ceiling, its approver and whether it can be undone;
    # the forbidden list is shown too, because "what no agent may ever do" is the most
    # important row on the governance screen.
    actions = []
    for action, rule in sorted(st.catalogue.policy.actions.items()):
        actions.append({
            "action": action,
            "max_level": rule.max_level,
            "approver": rule.approver,
            "reversible": rule.reversible,
            "escalate_over": getattr(rule, "escalate_over", None),
            "escalate_to": getattr(rule, "escalate_to", None),
        })
    for action in sorted(st.catalogue.policy.forbidden):
        actions.append({
            "action": action,
            "max_level": "—",
            "approver": None,
            "reversible": False,
            "escalate_over": None,
            "forbidden": True,
        })
    return {
        "principal": principal.as_dict(),
        "may_approve_roles": [r for r in roles if principal.may(r)],
        "catalogue_roles": roles,
        "action_rules": actions,
        "forbidden": sorted(st.catalogue.policy.forbidden),
        "tenant_ceiling": getattr(st.catalogue.policy, "tenant_ceiling", "A3"),
        "read_only": not principal.authenticated,
        "languages": list(st.catalogue.languages),
        "departments": [
            {
                "id": dept.id,
                "name": dept.name.model_dump(),
                "zone": dept.zone,
                "wave": dept.wave,
                "mission": dept.mission.model_dump(),
                "level": st.level_of(dept.id),
            }
            for dept in st.catalogue.departments
        ],
    }


@router.get("/api/overview")
def overview(request: Request) -> dict[str, Any]:
    st = state(request)
    store = st.store
    now = st.now()

    orders = store.list_object_states("sales_order", limit=20000)
    open_orders = [o for o in orders if o["state"].get("status") in OPEN_ORDER_STATES]
    machines = store.list_object_states("machine", limit=500)
    items = store.list_object_states("item", limit=2000)
    pending = store.list_proposals(status="pending", limit=500)
    live = store.list_intentions(live_only=True, limit=2000)

    # -- a day's activity, straight from the log --------------------------
    since = now - timedelta(days=1)
    events_24h = 0
    seq = store.max_seq()
    scanned = 0
    step = 500
    while seq > 0 and scanned < 40000:
        batch = store.read_events(after_seq=max(0, seq - step), limit=step)
        if not batch:
            break
        reached = False
        for record in reversed(batch):
            if record.event.recorded_at <= since:
                reached = True
                break
            events_24h += 1
        scanned += len(batch)
        if reached:
            break
        seq -= step

    late_orders = 0
    for order in open_orders:
        due = parse_iso(order["state"].get("due_at"))
        if due is not None and due < now:
            late_orders += 1

    machines_down = [m["object_id"] for m in machines
                     if m["state"].get("status") in ("down", "failed")]
    stockouts = [i["object_id"] for i in items
                 if float(i["state"].get("on_hand", 0) or 0) <= 0 and i["state"].get("active")]

    engine = KpiEngine(store, st.catalogue, clock=st.now)
    exceptions = engine.exceptions()

    audit = st.audit.verify()
    return {
        "at": _iso(now),
        "counts": {
            "events": store.event_count(),
            "objects": len(orders) + len(machines) + len(items),
            "open_orders": len(open_orders),
            "late_orders": late_orders,
            "machines": len(machines),
            "machines_down": len(machines_down),
            "items": len(items),
            "stockouts": len(stockouts),
            "pending_approvals": len(pending),
            "live_intentions": len(live),
            "events_24h": events_24h,
        },
        "attention": {
            "machines_down": machines_down,
            "stockouts": stockouts,
            "pending": [
                {
                    "id": p["id"],
                    "action": p["action"],
                    "agent_id": p.get("agent_id"),
                    "amount": p.get("amount", 0),
                    "created_at": p.get("created_at"),
                }
                for p in pending[:8]
            ],
        },
        "kpis": {
            "exceptions": exceptions[:6],
            "total": len(engine.for_all()),
        },
        "integrity": {
            "audit_ok": audit.ok,
            "audit_records": audit.records,
            "audit_head": audit.head if hasattr(audit, "head") else None,
            "last_seq": store.max_seq(),
            # The kill switch is a control state, not a derived KPI: the home screen must be
            # able to say "the twin is stopped" before it says anything about the company.
            "kill_switch": st.kill.global_engaged(),
        },
        "agents": st.registry.summary() if hasattr(st.registry, "summary") else [],
    }


@router.get("/api/activity")
def activity(request: Request, limit: int = Query(default=60, ge=1, le=500)) -> dict[str, Any]:
    """The newest events, newest first, with the objects they touched."""
    st = state(request)
    store = st.store
    top = store.max_seq()
    out: list[dict[str, Any]] = []
    cursor = top + 1
    # walk backwards in windows until the page is full or the log runs out
    while len(out) < limit and cursor > 0:
        batch = store.read_events(after_seq=max(0, cursor - 200), limit=200)
        if not batch:
            break
        for record in reversed(batch):
            if len(out) >= limit:
                break
            if record.seq >= cursor:
                continue
            out.append({
                "seq": record.seq,
                "type": record.event.type,
                "source": record.event.source,
                "occurred_at": _iso(record.event.occurred_at),
                "recorded_at": _iso(record.event.recorded_at),
                "objects": [f"{ref.type}:{ref.id}" for ref in record.event.objects],
                "summary": _summarise(record.event.type, record.event.data),
            })
        cursor = batch[0].seq
    return {"events": out, "total": store.event_count()}


def _summarise(event_type: str, data: dict[str, Any]) -> str:
    """One honest line per event. Never invents a number that is not in the payload."""
    for key in ("order_id", "po_id", "machine_id", "item_id", "supplier_id", "item"):
        if key in data:
            head = f"{key.replace('_id', '')} {data[key]}"
            break
    else:
        head = event_type.rsplit(".", 1)[-1].replace("_", " ")
    for key in ("quantity", "qty", "delta", "amount", "vibration_mm_s", "hours"):
        if key in data and isinstance(data[key], (int, float)):
            return f"{head} · {key.replace('_', ' ')} {data[key]:g}"
    if "reason" in data:
        return f"{head} · {data['reason']}"
    return head


@router.get("/api/kpis")
def kpis(request: Request, department: str | None = None) -> dict[str, Any]:
    st = state(request)
    engine = KpiEngine(st.store, st.catalogue, clock=st.now)
    if department:
        if not st.catalogue.has_department(department):
            raise HTTPException(404, f"unknown department {department!r}")
        rows = [dict(r.as_dict(), department=department) for r in engine.for_department(department)]
    else:
        rows = engine.for_all()
    return {"kpis": rows, "exceptions": engine.exceptions(), "at": st.now_iso()}


@router.get("/api/readiness")
def readiness(request: Request, persist: bool = False) -> dict[str, Any]:
    """Gate L0: what the feed is worth, per source, before any number is trusted.

    ``persist=true`` records the report against the twin's own clock so a later question
    ("was the data good enough when we decided?") can be answered from the log rather than
    from memory. It is off by default: a read must not write.
    """
    from tawam.ingest.readiness import build_report

    st = state(request)
    report = build_report(st.store, st.catalogue, clock=st.now)
    payload = report.as_dict()
    if persist:
        st.store.record_readiness("api:/api/readiness", payload)
        payload["persisted"] = True
    return payload
