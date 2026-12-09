"""The application factory.

SPDX-License-Identifier: Apache-2.0

One process serves both halves of the deliverable: the JSON API under ``/api`` and the
single-page application under ``/``. There is no build step for the front end — it is
plain HTML, CSS and ES modules served from ``web/`` — because a demo that needs Node,
npm and a bundler to boot is a demo that fails on the reviewer's machine.
"""

from __future__ import annotations

import logging
import os
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any

from fastapi import FastAPI, Request
from fastapi.responses import FileResponse, JSONResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles

from .routes_agents import router as agents_router
from .routes_cash import router as cash_router
from .routes_coordination import router as coordination_router
from .routes_erp import router as erp_router
from .routes_inbox import router as inbox_router
from .routes_lab import router as lab_router
from .routes_ops import router as ops_router
from .routes_overview import router as overview_router
from .routes_stream import router as stream_router
from .state import AppState, build_state
from tawam.runtime_paths import runtime_dir

LOG = logging.getLogger("tawam.api")

WEB_ROOT = runtime_dir("web")


def create_app(state: AppState | None = None, *, web_root: Path | None = None) -> FastAPI:
    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        st: AppState = app.state.tawam
        if st.demo and st.store.event_count() == 0 and os.environ.get(
            "TAWAM_AUTOSEED", "1"
        ) not in ("0", "false"):
            import asyncio

            from .seed import seed_twin

            LOG.info("tawam: empty twin, loading the synthetic company")
            started = asyncio.get_running_loop().time()
            result = await asyncio.to_thread(seed_twin, st)
            LOG.info("tawam: seeded %s events in %.1fs", result.get("ingest", {}).get("accepted"),
                     asyncio.get_running_loop().time() - started)
        LOG.info("tawam %s ready: %s events, catalogue %s, twin time %s",
                 st.catalogue.version, st.store.event_count(), st.runtime.catalogue_hash(),
                 st.now_iso())
        yield
        st.store.close()

    app = FastAPI(
        title="Tawam — digital twin of a small manufacturer",
        version="0.1.0a0",
        description=(
            "An event-sourced digital twin with eighteen governed BDI agents, a discrete-event "
            "model behind every prediction, and a hash-chained audit trail behind every action."
        ),
        lifespan=lifespan,
        docs_url="/api/docs",
        openapi_url="/api/openapi.json",
    )
    app.state.tawam = state or build_state()

    for router in (overview_router, agents_router, inbox_router, lab_router,
                   cash_router, coordination_router, erp_router, ops_router,
                   stream_router):
        app.include_router(router)

    @app.middleware("http")
    async def no_store(request: Request, call_next):  # type: ignore[no-untyped-def]
        response = await call_next(request)
        if request.url.path.startswith("/api/") and request.url.path != "/api/stream":
            response.headers["Cache-Control"] = "no-store"
        return response

    @app.exception_handler(KeyError)
    async def key_error(request: Request, exc: KeyError) -> JSONResponse:
        return JSONResponse({"detail": str(exc.args[0]) if exc.args else "not found"},
                            status_code=404)

    root = Path(web_root) if web_root else WEB_ROOT
    if root.exists():
        _mount_web(app, root)
    else:  # pragma: no cover - packaging accident
        @app.get("/")
        def no_web() -> dict[str, str]:
            return {"detail": "web/ is missing from this installation", "api": "/api/docs"}
    return app


def _mount_web(app: FastAPI, root: Path) -> None:
    assets = root / "assets"
    if assets.exists():
        app.mount("/assets", StaticFiles(directory=assets), name="assets")

    @app.get("/", include_in_schema=False)
    def index() -> Any:
        page = root / "index.html"
        if not page.exists():  # pragma: no cover
            return RedirectResponse("/api/docs")
        return FileResponse(page, media_type="text/html; charset=utf-8")

    @app.get("/{page}", include_in_schema=False)
    def second_level(page: str) -> Any:
        """Serve real files if they exist, otherwise let the client router handle the path."""
        candidate = (root / page).resolve()
        if candidate.is_file() and root.resolve() in candidate.parents:
            return FileResponse(candidate)
        if page.startswith("api/"):
            return JSONResponse({"detail": f"no such endpoint /{page}"}, status_code=404)
        return FileResponse(root / "index.html", media_type="text/html; charset=utf-8")


def demo_state(db: str | Path | None = None) -> AppState:
    """A state backed by a throwaway SQLite file, for tests and for the seed script."""
    if db is not None:
        os.environ["TAWAM_DB"] = str(db)
    return build_state()


app = None  # populated by ``uvicorn tawam.api.app:create_app --factory``
