"""Application state: one store, one runtime, one bus — created once and injected.

SPDX-License-Identifier: Apache-2.0
"""

from __future__ import annotations

import os
import threading
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from pathlib import Path

from tawam.catalog import Catalogue, load_catalogue
from tawam.contracts import utc_now
from tawam.governance import AgentRegistry, AuditLog
from tawam.runtime import AgentRuntime
from tawam.runtime.cycle import KillSwitch
from tawam.sim import ScenarioEngine
from tawam.store.base import Store
from tawam.runtime_paths import runtime_data_dir

from .events import EventBus



def _store_from_env() -> Store:
    """SQLite by default; PostgreSQL when ``TAWAM_DATABASE_URL`` names one.

    The demo must work from a clean checkout with no services running, so the default is a
    file under ``.tawam/`` in the repository root — created on first boot, never committed.
    """
    dsn = os.environ.get("TAWAM_DATABASE_URL", "").strip()
    if dsn.startswith(("postgres://", "postgresql://")):
        from tawam.store.postgres import PostgresStore

        # Migrations are the owner's work, not the application's. When the database was
        # provisioned ahead of the app -- compose.yaml mounts migrations/postgres into the
        # container's init directory, which runs them as the superuser -- the application
        # connects as the least-privilege role and must NOT try to create the schema: that
        # role has no CREATE on the database, and PostgreSQL refuses with
        # "permission denied for database". TAWAM_PG_MIGRATE=0 says so explicitly.
        migrate = os.environ.get("TAWAM_PG_MIGRATE", "1").strip().lower() not in (
            "0", "false", "no",
        )
        return PostgresStore(dsn, migrate=migrate)
    default_db = runtime_data_dir() / "twin.db"
    path = Path(os.environ.get("TAWAM_DB", default_db)).expanduser()
    path.parent.mkdir(parents=True, exist_ok=True)
    from tawam.store.sqlite import SQLiteStore

    return SQLiteStore(path)


@dataclass
class AppState:
    """Process-wide singletons. FastAPI dependencies read from ``request.app.state.tawam``."""

    catalogue: Catalogue
    store: Store
    bus: EventBus = field(default_factory=EventBus)
    lock: threading.RLock = field(default_factory=threading.RLock)
    demo: bool = False
    seeded_at: str | None = None

    def __post_init__(self) -> None:
        self.audit = AuditLog(self.store, clock=self.now)
        self.registry = AgentRegistry(self.store, self.catalogue, clock=self.now)
        self.runtime = AgentRuntime(
            self.store,
            self.catalogue,
            clock=self.now,
            registry=self.registry,
            audit=self.audit,
        )
        self.sim = ScenarioEngine(self.store, clock=self.now)
        self.kill = KillSwitch(self.store)

    # -- the twin's own clock ---------------------------------------------
    def now(self) -> datetime:
        """The twin's "now": the anchor written when it was seeded, plus any advance.

        A synthetic company's history ends in the past relative to wall-clock time. Saying
        "three minutes ago" about an event from March while the browser shows December
        would be a lie on screen, so the demo runs on an explicit clock:
        ``twin.now_iso`` is the instant the seeded history ends, and ``POST /api/clock``
        moves it. Nothing else in the system reads wall-clock time except ``utc_now`` for
        audit stamps on live actions.

        A deployment against a live plant sets ``twin.now_iso`` to null and the twin then
        follows real time.
        """
        from tawam.store.base import parse_iso

        anchor = parse_iso(self.store.get_control("twin.now_iso")) or utc_now()
        offset = float(self.store.get_control("twin.clock_offset_hours") or 0)
        return anchor + timedelta(hours=offset)

    def anchor_now(self, when: datetime) -> None:
        self.store.set_control("twin.now_iso", when.isoformat())
        self.store.set_control("twin.clock_offset_hours", 0)

    # -- convenience ------------------------------------------------------
    def department(self, department_id: str):
        return self.catalogue.department(department_id)

    def level_of(self, agent_id: str) -> str:
        from tawam.governance.registry import autonomy_level_for

        return autonomy_level_for(self.registry, agent_id)

    def now_iso(self) -> str:
        return self.now().isoformat()

    def snapshot_counts(self) -> dict[str, int]:
        return {
            "events": self.store.event_count(),
            "objects": sum(
                len(self.store.list_object_states(t, limit=100_000))
                for t in ("machine", "sales_order", "item", "supplier", "purchase_order")
            ),
            "proposals": len(self.store.list_proposals(limit=100_000)),
            "agents": len(self.store.list_agents()),
        }


def build_state(db: str | Path | None = None) -> AppState:
    """Assemble the running twin.

    ``db`` overrides the database file, which is what tests and the seed script want: the
    environment stays untouched when a caller names its own store.
    """
    catalogue = load_catalogue()
    if db is not None:
        # A caller may name either backend: a path is SQLite, a URL is PostgreSQL. Without
        # this, a test that points the app at the production database silently gets a
        # SQLite file called "postgresql:/…" and the backend it meant to exercise is never
        # touched.
        target = str(db)
        if target.startswith(("postgres://", "postgresql://")):
            from tawam.store.postgres import PostgresStore

            store: Store = PostgresStore(target)
        else:
            from tawam.store.sqlite import SQLiteStore

            store = SQLiteStore(Path(target))
    else:
        store = _store_from_env()
    state = AppState(catalogue=catalogue, store=store)
    state.demo = os.environ.get("TAWAM_DEMO", "1") not in ("0", "false", "")
    return state
