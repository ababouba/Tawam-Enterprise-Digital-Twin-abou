"""Ingest, cycles, the twin clock, and the server-sent-event stream.

SPDX-License-Identifier: Apache-2.0

Three write paths, each with the same shape as the CLI:

``POST /api/events``   validate → append → project → notify
``POST /api/cycles``   refresh beliefs → deliberate → propose → (maybe) execute
``POST /api/clock``    move the twin's clock forward, which is how a demo replays a week

``GET /api/stream`` is the only long-lived response. It carries notifications only: the
client refetches the authoritative projection, so a dropped connection costs nothing and a
reconnect resumes from the last event id it saw.
"""

from __future__ import annotations

import asyncio
import json
from collections.abc import AsyncIterator
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import StreamingResponse

from tawam.ingest import Ingester
from tawam.projections import ProjectionRunner

from .auth import Principal, require
from .deps import state
from .schemas import CycleRequest, IngestRequest

router = APIRouter(tags=["stream"])

CYCLE_ROLES = ("twin_office_manager", "plant_manager")


@router.post("/api/events")
def ingest(request: Request, body: IngestRequest,
           principal: Principal = Depends(require(
               "twin_office_manager", "plant_manager", "production_manager",
               "purchasing_manager", "maintenance_manager", "warehouse_manager"))) -> dict:
    """Partner ingress. Every event is validated against the catalogue before it exists."""
    st = state(request)
    payload = []
    for raw in body.events:
        item = dict(raw)
        item.setdefault("source", body.source)
        if "recorded_at" not in item:
            item["recorded_at"] = st.now_iso()
        payload.append(item)
    with st.lock:
        summary = Ingester(st.store, st.catalogue, clock=st.now).ingest_many(payload)
        applied = ProjectionRunner(st.store).run()
    st.audit.record(actor=principal.user, action="events.ingested",
                    object_ref=f"source:{body.source}",
                    detail={"accepted": summary.accepted, "duplicates": summary.duplicates,
                            "rejected": summary.rejected, "conflicts": summary.conflicts})
    st.bus.publish("events", {"accepted": summary.accepted, "source": body.source,
                              "rejected": summary.rejected})
    return {"ingest": summary.as_dict(), "projection": applied}


@router.post("/api/import/csv")
def import_csv_route(request: Request, body: dict[str, Any],
                     principal: Principal = Depends(require(
                         "twin_office_manager", "plant_manager"))) -> dict[str, Any]:
    """Import a CSV with a column mapping and answer with a report a steward can act on.

    A rejected row is not a failed request: the response is 200 with the accepted rows in the
    log and every refusal explained. 422 is reserved for the mapping itself being wrong, because
    that is the one case where the steward must fix the file before anything else happens.
    """
    from tawam.ingest.csv_import import import_csv

    st = state(request)
    text = body.get("csv") or ""
    mapping = body.get("mapping") or {}
    if not text.strip():
        raise HTTPException(422, {"csv": "the request carries no csv text"})
    if not isinstance(mapping, dict) or not mapping:
        raise HTTPException(422, {"mapping": "a mapping of target field -> column is required"})
    with st.lock:
        report = import_csv(st.store, st.catalogue, text=text,
                            mapping={str(k): str(v) for k, v in mapping.items()},
                            source=str(body.get("source") or "csv"),
                            dry_run=bool(body.get("dry_run")),
                            clock=st.now)
        applied = ProjectionRunner(st.store).run() if not body.get("dry_run") else {}
    payload = report.as_dict(limit=int(body.get("limit") or 200))
    payload["projection"] = applied
    st.audit.record(actor=principal.user, action="events.imported",
                    object_ref=f"source:{payload['source']}",
                    detail={"rows": payload["rows"], "accepted": payload["accepted"],
                            "rejected": payload["rejected"], "dry_run": bool(body.get("dry_run")),
                            "reasons": payload["reasons"]})
    if report.mapping_problems:
        raise HTTPException(422, {
            "mapping": report.mapping_problems,
            "report": payload,
            "hint": "the mapping is checked before any row is read, so nothing was imported",
        })
    return payload


@router.get("/api/import/mapping")
def mapping_template() -> dict[str, Any]:
    """The smallest mapping that works, with the fields the envelope understands.

    A steward should not have to read the code to learn that ``occurred_at`` is required.
    """
    from tawam.ingest.csv_import import import_report_example

    return import_report_example()


@router.post("/api/cycles")
def run_cycle(request: Request, body: CycleRequest,
              principal: Principal = Depends(require(*CYCLE_ROLES))) -> dict[str, Any]:
    """One deliberate step of one agent. The whole cycle is one transaction in effect."""
    st = state(request)
    if not st.catalogue.has_department(body.department):
        raise HTTPException(404, f"unknown department {body.department!r}")
    if body.advance_hours:
        _advance(st, body.advance_hours)
    with st.lock:
        result = st.runtime.cycle(body.department, subjects=body.subjects)
    payload = result.as_dict()
    st.audit.record(actor=principal.user, action="cycle.ran",
                    object_ref=f"agent:{body.department}",
                    detail={"adopted": payload["adopted"], "proposals": payload["proposals"],
                            "skipped": payload["skipped"]})
    st.bus.publish("cycle", payload)
    return payload


@router.post("/api/cycles/all")
def run_all_cycles(request: Request, advance_hours: float = 0,
                   principal: Principal = Depends(require(*CYCLE_ROLES))) -> dict[str, Any]:
    """Every office, in wave order. Used by the demo's "run a day" button."""
    st = state(request)
    if advance_hours:
        _advance(st, advance_hours)
    out: list[dict[str, Any]] = []
    with st.lock:
        for department in sorted(st.catalogue.departments, key=lambda d: (d.wave, d.id)):
            out.append(st.runtime.cycle(department.id).as_dict())
    adopted = sum(len(r["adopted"]) for r in out)
    proposals = sum(len(r["proposals"]) for r in out)
    st.audit.record(actor=principal.user, action="cycles.ran_all",
                    object_ref="twin",
                    detail={"offices": len(out), "adopted": adopted,
                            "proposals": proposals})
    st.bus.publish("cycle", {"all": True, "adopted": adopted, "proposals": proposals})
    return {"cycles": out, "adopted": adopted, "proposals": proposals,
            "at": st.now_iso()}


@router.post("/api/demo/seed")
def seed(request: Request, principal: Principal = Depends(require(*CYCLE_ROLES))) -> dict[str, Any]:
    """Load the synthetic company if the twin is empty. Idempotent: never doubles a history."""
    from .seed import SeedOptions, seed_twin

    st = state(request)
    with st.lock:
        result = seed_twin(st, SeedOptions())
    st.bus.publish("seed", {"skipped": result.get("skipped"), "counts": result.get("counts")})
    return result


@router.get("/api/clock")
def get_clock(request: Request) -> dict[str, Any]:
    st = state(request)
    offset = st.store.get_control("twin.clock_offset_hours") or 0
    return {"at": st.now_iso(), "offset_hours": offset}


@router.post("/api/clock")
def set_clock(request: Request, hours: float,
              principal: Principal = Depends(require(*CYCLE_ROLES))) -> dict[str, Any]:
    st = state(request)
    _advance(st, hours)
    st.audit.record(actor=principal.user, action="twin.clock.advanced",
                    object_ref="twin", detail={"hours": hours})
    st.bus.publish("clock", {"offset_hours": st.store.get_control(
        "twin.clock_offset_hours") or 0})
    return get_clock(request)


def _advance(st: Any, hours: float) -> None:
    current = float(st.store.get_control("twin.clock_offset_hours") or 0)
    st.store.set_control("twin.clock_offset_hours", current + float(hours))


@router.get("/api/stream")
async def stream(request: Request, max_frames: int = 0) -> StreamingResponse:
    """Server-sent events. Notifications only; the client refetches what it needs.

    ``max_frames`` closes the stream after that many frames (0 = never). The browser never
    sends it; a caller that wants one frame -- a smoke test, a curl, a script checking that the
    stream is alive -- sends ``?max_frames=1`` and gets an answer instead of a connection it
    has to abandon. Without it, anything that reads the stream to completion waits forever,
    which is exactly how a test suite hangs instead of failing.
    """
    st = state(request)
    st.bus.attach_loop(asyncio.get_running_loop())
    try:
        last_id = int(request.headers.get("last-event-id") or 0)
    except ValueError:
        last_id = 0
    queue, replay = st.bus.subscribe(after=last_id)

    async def generator() -> AsyncIterator[bytes]:
        sent = 0
        try:
            yield b"retry: 3000\n\n"
            sent += 1
            if max_frames > 0:
                # A bounded caller is usually a checker: say the stream is up and the twin is
                # reachable, instead of making it wait for traffic that may be minutes away.
                yield _frame(0, "ready", {"twin": "tawam", "clock": st.now_iso()})
                sent += 1
            for note in replay:
                yield _frame(note.id, note.topic, note.data)
                sent += 1
            while max_frames <= 0 or sent < max_frames:
                if await request.is_disconnected():
                    break
                try:
                    note = await asyncio.wait_for(queue.get(), timeout=15.0)
                except TimeoutError:
                    # a keep-alive comment keeps proxies from closing an idle stream
                    yield b": keep-alive\n\n"
                    sent += 1
                    continue
                yield _frame(note.id, note.topic, note.data)
                sent += 1
        finally:
            st.bus.unsubscribe(queue)

    return StreamingResponse(
        generator(),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache, no-transform",
            "Connection": "keep-alive",
            "X-Accel-Buffering": "no",
        },
    )


def _frame(note_id: int, topic: str, data: dict[str, Any]) -> bytes:
    body = json.dumps(data, ensure_ascii=False, separators=(",", ":"))
    return f"id: {note_id}\nevent: {topic}\ndata: {body}\n\n".encode()


@router.get("/api/history/{object_type}/{object_id}")
def history(request: Request, object_type: str, object_id: str,
            limit: int = 200) -> dict[str, Any]:
    """Everything that ever happened to one thing, in the order the twin learned it."""
    st = state(request)
    records = st.store.read_events_for_object(object_type, object_id, limit=limit)
    state_row = st.store.get_object_state(object_type, object_id)
    return {
        "object": f"{object_type}:{object_id}",
        "state": state_row["state"] if state_row else None,
        "as_of": state_row["as_of"] if state_row else None,
        "events": [
            {
                "seq": record.seq,
                "type": record.event.type,
                "occurred_at": record.event.occurred_at.isoformat(),
                "recorded_at": record.event.recorded_at.isoformat(),
                "data": record.event.data,
            }
            for record in records
        ],
    }
