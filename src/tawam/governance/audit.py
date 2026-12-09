"""The audit trail: a hash chain over every consequential act.

SPDX-License-Identifier: Apache-2.0

    hash = H(prev_hash + canonical(record))

Each record commits to its predecessor, so removing or editing one breaks every hash
after it. The verification job recomputes the chain from genesis and reports the first
record that does not match. Rows are append-only at the privilege level in PostgreSQL, so
the check is a second line rather than the only one.

What is recorded, by design: proposals, decisions, executions, policy refusals, suspension,
kill switch, registry promotion, readiness acceptance, conflict detection. Not recorded:
free text of customers, patient data, anything that would need retention rules to be safe.
"""

from __future__ import annotations

import hashlib
from dataclasses import dataclass
from typing import Any

from tawam.contracts import canonical_json, utc_now
from tawam.store.base import Store


@dataclass
class AuditVerification:
    ok: bool
    records: int
    first_bad: int | None = None
    detail: str = ""
    head: str = ""

    def as_dict(self) -> dict[str, Any]:
        return {"ok": self.ok, "records": self.records, "first_bad": self.first_bad,
                "detail": self.detail, "head": self.head}


class AuditLog:
    def __init__(self, store: Store, clock: Any = utc_now) -> None:
        self.store = store
        self.clock = clock

    def record(self, *, actor: str, action: str, object_ref: str,
               detail: dict[str, Any] | None = None) -> str:
        at = self.clock().isoformat()
        return self.store.append_audit(actor=actor, action=action, object_ref=object_ref,
                                       detail=detail or {}, at=at)

    def rows(self, limit: int = 200) -> list[dict[str, Any]]:
        return self.store.audit_rows(limit=limit)

    def verify(self, limit: int = 100_000) -> AuditVerification:
        """Recompute the chain in insertion order and report the first broken link."""
        rows = list(reversed(self.store.audit_rows(limit=limit)))  # oldest first
        prev = "genesis"
        for row in rows:
            body = {
                "at": row["at"],
                "actor": row["actor"],
                "action": row["action"],
                "object_ref": row["object_ref"],
                "detail": row["detail"],
            }
            expected = hashlib.sha256(
                (prev + canonical_json(body)).encode("utf-8")
            ).hexdigest()
            if expected != row["hash"] or row["prev_hash"] != prev:
                return AuditVerification(
                    ok=False,
                    records=len(rows),
                    first_bad=row["seq"],
                    detail="hash mismatch: the record or its predecessor was altered",
                    head=rows[-1]["hash"] if rows else "",
                )
            prev = row["hash"]
        return AuditVerification(ok=True, records=len(rows), head=prev)
