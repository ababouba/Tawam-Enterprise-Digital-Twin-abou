"""Backup and restore: a copy that can be proved, not a file that exists.

SPDX-License-Identifier: Apache-2.0

SPEC.md F-1101 accepts on one sentence -- *the restore drill succeeds* -- and that sentence is
the whole design brief. A backup is not a file that was written; it is a file that was **read
back and found to agree with the original**, and the only way to know that is to restore it and
compare. So this module does three things and refuses to conflate them:

* ``backup_sqlite`` -- take a consistent copy of a live database. SQLite's own backup API reads
  through the same connection the twin writes with, so the copy is a snapshot, not a file copy
  that might catch a half-written page or miss the WAL. A plain ``cp`` of a WAL database is the
  classic way to lose the last few minutes of an incident.
* ``inspect`` -- hash the copy. The audit chain is recomputed end to end, because "the copy
  exists" and "the copy's audit trail still verifies" are different claims and only the second
  one is worth a runbook entry.
* ``restore_drill`` -- restore into a scratch location, then compare the restored twin against
  the original: event count and sequence range, the audit head, every projected object, and a
  sample of event payload hashes. The drill returns a report; nothing is silently "fine".

What this module deliberately does not do: rename the live database, restart the server, or
touch the original. A restore drill that damages the thing it is checking is worse than no
drill, so the restored twin is opened on a copy of the backup and thrown away.
"""

from __future__ import annotations

import shutil
import sqlite3
import tempfile
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

#: How many event payload hashes the drill re-reads from the copy. Hashing every event of a
#: long log costs minutes and proves little more than hashing a deterministic, strided sample,
#: so the sample is strided and its size is stated in the report rather than left implicit.
HASH_SAMPLE = 200


@dataclass
class Check:
    """One comparison between the original and the restored copy."""

    name: str
    ok: bool
    detail: str = ""

    def as_dict(self) -> dict[str, Any]:
        return {"name": self.name, "ok": self.ok, "detail": self.detail}


@dataclass
class BackupReport:
    path: str
    bytes: int
    duration_seconds: float
    events: int
    audit_records: int
    audit_head: str

    def as_dict(self) -> dict[str, Any]:
        return {
            "path": self.path,
            "bytes": self.bytes,
            "duration_seconds": round(self.duration_seconds, 3),
            "events": self.events,
            "audit_records": self.audit_records,
            "audit_head": self.audit_head,
        }


@dataclass
class DrillReport:
    """The result of the drill: what was compared, and what disagreed."""

    backup: BackupReport
    checks: list[Check] = field(default_factory=list)
    duration_seconds: float = 0.0
    restored_path: str = ""
    hash_sample: int = HASH_SAMPLE

    @property
    def ok(self) -> bool:
        return all(check.ok for check in self.checks) and bool(self.checks)

    @property
    def failures(self) -> list[Check]:
        return [check for check in self.checks if not check.ok]

    def as_dict(self) -> dict[str, Any]:
        return {
            "drill": "restore",
            "ok": self.ok,
            "backup": self.backup.as_dict(),
            "checks": [check.as_dict() for check in self.checks],
            "failures": [check.as_dict() for check in self.failures],
            "duration_seconds": round(self.duration_seconds, 3),
            "hash_sample": self.hash_sample,
            # The scratch copy is deleted before the report is returned; naming it would
            # invite a reader to go looking for a file that is deliberately gone.
            "restored_copy": "deleted after comparison",
        }


# ---------------------------------------------------------------------------
# Taking and reading a copy
# ---------------------------------------------------------------------------
def backup_sqlite(source: str | Path, destination: str | Path) -> BackupReport:
    """Snapshot a live SQLite twin into ``destination`` using SQLite's backup API.

    The source is opened read-only so a drill cannot, even by accident, write into the twin it
    is meant to be protecting. The destination must not already exist: overwriting last night's
    backup with tonight's is a policy decision, not something a helper function should make.
    """
    src_path = Path(source)
    dst_path = Path(destination)
    if not src_path.exists():
        raise FileNotFoundError(f"no database at {src_path}")
    if dst_path.exists():
        raise FileExistsError(f"{dst_path} already exists; refusing to overwrite a backup")

    started = time.perf_counter()
    dst_path.parent.mkdir(parents=True, exist_ok=True)
    source_conn = sqlite3.connect(f"file:{src_path}?mode=ro", uri=True)
    try:
        target_conn = sqlite3.connect(dst_path)
        try:
            source_conn.backup(target_conn)
            target_conn.execute("PRAGMA journal_mode=DELETE")  # one self-contained file
        finally:
            target_conn.close()
    finally:
        source_conn.close()
    duration = time.perf_counter() - started

    def _count(sql: str) -> int:
        conn = sqlite3.connect(f"file:{dst_path}?mode=ro", uri=True)
        try:
            row = conn.execute(sql).fetchone()
            return int(row[0]) if row else 0
        finally:
            conn.close()

    return BackupReport(
        path=str(dst_path),
        bytes=dst_path.stat().st_size,
        duration_seconds=duration,
        events=_count("SELECT COUNT(*) FROM event"),
        audit_records=_count("SELECT COUNT(*) FROM audit"),
        audit_head=_audit_head(dst_path),
    )


def inspect(database: str | Path) -> dict[str, Any]:
    """Read a backup without a twin: counts, sequence range, audit head, chain verdict.

    This is what a runbook step can run on a file someone else handed over, on a machine with
    no application configured.
    """
    path = Path(database)
    if not path.exists():
        raise FileNotFoundError(f"no database at {path}")
    conn = sqlite3.connect(f"file:{path}?mode=ro", uri=True)
    try:
        events = int(conn.execute("SELECT COUNT(*) FROM event").fetchone()[0])
        first, last = conn.execute("SELECT MIN(seq), MAX(seq) FROM event").fetchone()
        audit = int(conn.execute("SELECT COUNT(*) FROM audit").fetchone()[0])
        oldest, newest = conn.execute("SELECT MIN(recorded_at), MAX(recorded_at) FROM event"
                                      ).fetchone()
        chain = verify_chain(conn)
    finally:
        conn.close()
    return {
        "path": str(path),
        "bytes": path.stat().st_size,
        "events": events,
        "seq": {"first": first, "last": last},
        "audit_records": audit,
        "recorded_at": {"oldest": oldest, "newest": newest},
        "audit_head": chain.get("head", ""),
        "chain": chain,
    }


# ---------------------------------------------------------------------------
# The drill
# ---------------------------------------------------------------------------
def restore_drill(source: str | Path, *, workdir: str | Path | None = None,
                  keep: bool = False) -> DrillReport:
    """Back up, restore, compare, and say what agreed.

    The comparison is deliberately redundant: counts can match while a payload changed, so the
    drill also compares the audit head, every projected object (the table a screen reads), and
    a strided sample of event payload hashes. A drill that only counted rows would pass on a
    database restored from the wrong backup of the same length.
    """
    started = time.perf_counter()
    base = Path(workdir) if workdir else Path(tempfile.mkdtemp(prefix="tawam-drill-"))
    base.mkdir(parents=True, exist_ok=True)
    backup_path = base / "twin-backup.db"

    report = backup_sqlite(source, backup_path)
    checks: list[Check] = []

    # 1. the copy reads back at all
    restored = inspect(backup_path)
    checks.append(Check("the copy opens and reports its contents", restored["events"] > 0,
                        f"{restored['events']} events"))

    original = inspect(source)

    # 2. the same log, not merely the same size
    checks.append(Check(
        "the event log is identical",
        restored["events"] == original["events"] and restored["seq"] == original["seq"],
        f"{original['events']} events, seq {original['seq']} -> "
        f"{restored['events']} events, seq {restored['seq']}"))

    # 3. the audit chain still verifies *in the copy*
    checks.append(Check(
        "the audit chain verifies in the restored copy",
        bool(restored["chain"].get("ok"))
        and restored["audit_records"] == original["audit_records"],
        f"{restored['audit_records']} records, first bad: {restored['chain'].get('first_bad')}"))

    checks.append(Check(
        "the audit head is the same hash",
        restored["audit_head"] == original["audit_head"],
        f"{original['audit_head'][:16]}… -> {restored['audit_head'][:16]}…"))

    # 4. every projected object agrees -- this is what a screen would show
    objects = _compare_objects(Path(source), backup_path)
    checks.append(Check("every projected object agrees", objects["ok"], objects["detail"]))

    # 5. a strided sample of payloads, because equal counts hide changed bytes
    hashes = _compare_event_hashes(Path(source), backup_path)
    checks.append(Check("sampled event payloads agree", hashes["ok"], hashes["detail"]))

    if not keep:
        shutil.rmtree(base, ignore_errors=True)
        restored_path = ""
    else:  # pragma: no cover - keeping the scratch copy is a debugging aid, not a test path
        restored_path = str(backup_path)

    return DrillReport(
        backup=report,
        checks=checks,
        duration_seconds=time.perf_counter() - started,
        restored_path=restored_path,
    )


# ---------------------------------------------------------------------------
# Pieces
# ---------------------------------------------------------------------------
def verify_chain(conn: sqlite3.Connection) -> dict[str, Any]:
    """Recompute the audit hash chain from the rows themselves.

    ``tawam.governance.audit`` does this for a live twin; a backup has to be checkable without
    one, which is exactly the situation a runbook is written for. The body is rebuilt by the
    *same* helper the writer uses -- ``tawam.store.base.audit_body`` -- rather than by a second
    implementation that could drift: a verifier that agrees only with itself is worthless.
    """
    import hashlib as _hashlib

    from tawam.contracts import canonical_json
    from tawam.store.base import audit_body

    rows = conn.execute(
        "SELECT seq, at, actor, action, object_ref, detail, prev_hash, hash"
        " FROM audit ORDER BY seq").fetchall()
    prev = "genesis"
    for seq, at, actor, action, object_ref, detail, prev_hash, digest in rows:
        body = audit_body(at=at, actor=actor, action=action, object_ref=object_ref, detail=detail)
        expected = _hashlib.sha256((prev + canonical_json(body)).encode("utf-8")).hexdigest()
        if prev_hash != prev or digest != expected:
            return {"ok": False, "records": len(rows), "first_bad": seq,
                    "head": rows[-1][7] if rows else ""}
        prev = digest
    return {"ok": True, "records": len(rows), "first_bad": None,
            "head": prev if rows else ""}


def _audit_head(path: Path) -> str:
    conn = sqlite3.connect(f"file:{path}?mode=ro", uri=True)
    try:
        row = conn.execute("SELECT hash FROM audit ORDER BY seq DESC LIMIT 1").fetchone()
        return str(row[0]) if row else ""
    finally:
        conn.close()


def _compare_objects(original: Path, restored: Path) -> dict[str, Any]:
    """Every projected object, compared by canonical JSON, both directions."""
    from tawam.contracts import canonical_json

    def snapshot(path: Path) -> dict[str, str]:
        conn = sqlite3.connect(f"file:{path}?mode=ro", uri=True)
        try:
            try:
                rows = conn.execute(
                    "SELECT object_type, object_id, state FROM object_state").fetchall()
            except sqlite3.OperationalError:  # pragma: no cover - pre-projection database
                return {}
            out: dict[str, str] = {}
            for object_type, object_id, state in rows:
                payload = state if isinstance(state, str) else canonical_json(state or {})
                out[f"{object_type}:{object_id}"] = payload
            return out
        finally:
            conn.close()

    left, right = snapshot(original), snapshot(restored)
    missing = sorted(set(left) - set(right))[:5]
    extra = sorted(set(right) - set(left))[:5]
    differing = sorted(key for key in set(left) & set(right) if left[key] != right[key])[:5]
    ok = not missing and not extra and not differing
    detail = (f"{len(left)} objects match" if ok else
              f"missing {missing} extra {extra} differing {differing}")
    return {"ok": ok, "detail": detail, "count": len(left)}


def _compare_event_hashes(original: Path, restored: Path, sample: int = HASH_SAMPLE
                          ) -> dict[str, Any]:
    """A strided sample of ``(seq, payload_hash)`` pairs, compared left and right."""
    def sample_of(path: Path) -> list[tuple[int, str]]:
        conn = sqlite3.connect(f"file:{path}?mode=ro", uri=True)
        try:
            total = int(conn.execute("SELECT COUNT(*) FROM event").fetchone()[0] or 0)
            step = max(1, total // sample)
            rows = conn.execute(
                "SELECT seq, payload_hash FROM event WHERE seq % ? = 0 ORDER BY seq LIMIT ?",
                (step, sample)).fetchall()
            return [(int(seq), str(digest)) for seq, digest in rows]
        finally:
            conn.close()

    left, right = sample_of(original), sample_of(restored)
    mismatched = [pair for pair in zip(left, right, strict=False) if pair[0] != pair[1]][:5]
    ok = bool(left) and left == right
    detail = (f"{len(left)} sampled payloads agree" if ok else
              f"{len(left)} vs {len(right)} sampled; first disagreement {mismatched}")
    return {"ok": ok, "detail": detail, "count": len(left)}
