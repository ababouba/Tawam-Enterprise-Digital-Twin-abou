"""The agent registry: agents are managed like staff, with evidence for every promotion.

SPDX-License-Identifier: Apache-2.0

Lifecycle: ``registered -> shadow -> probation -> certified -> suspended -> retired``.

Non-negotiable rules encoded here:

* A new *definition* (code + catalogue hash + prompts + model) restarts at ``shadow``,
  whatever the previous version had earned.
* Promotion needs a passed evaluation suite, a completed shadow period, reviewed
  acceptance/false-alarm numbers, a named human owner and a signature. No evidence, no
  promotion — this module refuses rather than warns.
* Any stage may be retired. Suspension may be entered from any stage and only leaves to
  ``shadow`` after review.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from tawam.catalog import Catalogue
from tawam.contracts import Lifecycle, lifecycle_allows, utc_now
from tawam.store.base import Store, utc_iso

STAGE_LEVEL: dict[str, str] = {
    Lifecycle.REGISTERED.value: "A0",
    Lifecycle.SHADOW.value: "A1",
    Lifecycle.PROBATION.value: "A2",
    Lifecycle.CERTIFIED.value: "A3",
    Lifecycle.SUSPENDED.value: "A0",
    Lifecycle.RETIRED.value: "A0",
}
STAGE_ORDER = [Lifecycle.REGISTERED, Lifecycle.SHADOW, Lifecycle.PROBATION,
               Lifecycle.CERTIFIED]


class PromotionRefused(PermissionError):
    """Raised when a promotion lacks evidence. The message names what is missing."""


@dataclass
class Evidence:
    """Everything a promotion must show. The owner sets the thresholds; we check presence."""

    evaluation_passed: bool = False
    evaluation_score: float | None = None
    evaluation_id: str | None = None
    shadow_days: int = 0
    proposals_decided: int = 0
    acceptance_rate: float | None = None
    false_alarms_per_week: float | None = None
    owner_user: str = ""
    signature: str = ""
    reviewed_by: str = ""

    def missing(self, minimum_shadow_days: int = 14, minimum_decisions: int = 20) -> list[str]:
        gaps = []
        if not self.evaluation_passed:
            gaps.append("evaluation suite not passed")
        if self.shadow_days < minimum_shadow_days:
            gaps.append(f"shadow period {self.shadow_days}d < {minimum_shadow_days}d")
        if self.proposals_decided < minimum_decisions:
            gaps.append(f"{self.proposals_decided} decisions < {minimum_decisions}")
        if self.acceptance_rate is None:
            gaps.append("acceptance rate not reviewed")
        if self.false_alarms_per_week is None:
            gaps.append("false alarms not reviewed")
        if not self.owner_user:
            gaps.append("no named human owner")
        if not self.signature:
            gaps.append("no signature")
        return gaps


@dataclass
class Scorecard:
    agent_id: str
    proposals: int = 0
    accepted: int = 0
    rejected: int = 0
    pending: int = 0
    acceptance_rate: float | None = None
    time_to_decision_hours: float | None = None
    token_cost_usd: float = 0.0
    incidents: int = 0
    gaps: int = 0
    misses: int = 0

    def as_dict(self) -> dict[str, Any]:
        return {
            "agent_id": self.agent_id,
            "proposals": self.proposals,
            "accepted": self.accepted,
            "rejected": self.rejected,
            "pending": self.pending,
            "acceptance_rate": self.acceptance_rate,
            "time_to_decision_hours": self.time_to_decision_hours,
            "token_cost_usd": self.token_cost_usd,
            "incidents": self.incidents,
            "gaps": self.gaps,
            "misses": self.misses,
        }


class AgentRegistry:
    def __init__(self, store: Store, catalogue: Catalogue, clock: Any = utc_now) -> None:
        self.store = store
        self.catalogue = catalogue
        self.clock = clock

    # -- registration ------------------------------------------------------
    def register(self, agent_id: str, *, version: str = "1.0.0",
                 owner_user: str = "unassigned", daily_token_budget: int = 0,
                 definition: dict[str, Any] | None = None) -> dict[str, Any]:
        """Every agent starts in shadow at A1: observing and recommending only."""
        self.catalogue.department(agent_id)  # raises for an unknown office
        row = {
            "agent_id": agent_id,
            "version": version,
            "level": STAGE_LEVEL[Lifecycle.SHADOW.value],
            "stage": Lifecycle.SHADOW.value,
            "owner_user": owner_user,
            "daily_token_budget": daily_token_budget,
            "catalogue_hash": self.catalogue_hash(),
            "definition": definition or {"office": agent_id, "contract": "catalogue-v1"},
        }
        self.store.upsert_agent(row)
        return row

    def register_all(self, owner_user: str = "project-owner") -> int:
        count = 0
        existing = {(r["agent_id"], r["version"]) for r in self.store.list_agents()}
        for dept in self.catalogue.departments:
            if (dept.id, "1.0.0") in existing:
                continue
            self.register(dept.id, owner_user=owner_user)
            count += 1
        return count

    def catalogue_hash(self) -> str:
        from tawam.contracts import sha256_of

        return sha256_of({
            "version": self.catalogue.version,
            "departments": sorted(self.catalogue.department_ids),
            "actions": sorted(self.catalogue.known_actions),
        })

    def get(self, agent_id: str, version: str | None = None) -> dict[str, Any] | None:
        rows = [r for r in self.store.list_agents() if r["agent_id"] == agent_id]
        if not rows:
            return None
        if version is None:
            return sorted(rows, key=lambda r: r["version"])[-1]
        return next((r for r in rows if r["version"] == version), None)

    # -- lifecycle ---------------------------------------------------------
    def promote(self, agent_id: str, evidence: Evidence, *, version: str | None = None,
                actor: str = "") -> dict[str, Any]:
        entry = self.get(agent_id, version)
        if entry is None:
            raise KeyError(f"agent {agent_id} is not registered")
        current = Lifecycle(entry["stage"])
        target = {
            Lifecycle.SHADOW: Lifecycle.PROBATION,
            Lifecycle.PROBATION: Lifecycle.CERTIFIED,
        }.get(current)
        if target is None:
            raise PromotionRefused(f"{agent_id} is {current}; nothing to promote from here")
        missing = evidence.missing()
        if missing:
            raise PromotionRefused("; ".join(missing))
        if not lifecycle_allows(current, target):
            raise PromotionRefused(f"illegal promotion {current} -> {target}")
        updated = dict(entry)
        updated.update(
            {
                "stage": target.value,
                "level": STAGE_LEVEL[target.value],
                "promoted_at": utc_iso(self.clock()),
                "promoted_by": evidence.reviewed_by or actor or evidence.owner_user,
                "owner_user": evidence.owner_user,
            }
        )
        self.store.upsert_agent(updated)
        self.store.append_audit(
            actor=evidence.reviewed_by or actor or "registry",
            action="agent.promoted",
            object_ref=f"agent:{agent_id}",
            detail={"from": current.value, "to": target.value,
                    "evidence": evidence.__dict__},
            at=utc_iso(self.clock()),
        )
        return updated

    def suspend(self, agent_id: str, reason: str, actor: str) -> dict[str, Any]:
        entry = self.get(agent_id)
        if entry is None:
            raise KeyError(f"agent {agent_id} is not registered")
        current = Lifecycle(entry["stage"])
        if current is Lifecycle.RETIRED:
            raise PromotionRefused("a retired agent cannot be suspended")
        updated = dict(entry)
        updated.update({"stage": Lifecycle.SUSPENDED.value, "level": "A0"})
        self.store.upsert_agent(updated)
        self.store.set_agent_suspended(agent_id, True, reason)
        self.store.append_audit(
            actor=actor, action="agent.suspended", object_ref=f"agent:{agent_id}",
            detail={"reason": reason, "from": current.value}, at=utc_iso(self.clock()),
        )
        return updated

    def reinstate(self, agent_id: str, *, reviewed_by: str, actor: str) -> dict[str, Any]:
        """Suspension only ever resolves back to shadow: autonomy is re-earned."""
        entry = self.get(agent_id)
        if entry is None:
            raise KeyError(f"agent {agent_id} is not registered")
        if Lifecycle(entry["stage"]) is not Lifecycle.SUSPENDED:
            raise PromotionRefused("only a suspended agent can be reinstated")
        if not reviewed_by:
            raise PromotionRefused("reinstatement needs a reviewed_by name")
        updated = dict(entry)
        updated.update({"stage": Lifecycle.SHADOW.value,
                        "level": STAGE_LEVEL[Lifecycle.SHADOW.value]})
        self.store.upsert_agent(updated)
        self.store.set_agent_suspended(agent_id, False, f"reinstated by {reviewed_by}")
        self.store.append_audit(
            actor=actor, action="agent.reinstated", object_ref=f"agent:{agent_id}",
            detail={"reviewed_by": reviewed_by}, at=utc_iso(self.clock()),
        )
        return updated

    def retire(self, agent_id: str, actor: str, reason: str = "") -> dict[str, Any]:
        entry = self.get(agent_id)
        if entry is None:
            raise KeyError(f"agent {agent_id} is not registered")
        updated = dict(entry)
        updated.update({"stage": Lifecycle.RETIRED.value, "level": "A0"})
        self.store.upsert_agent(updated)
        self.store.set_agent_suspended(agent_id, True, reason or "retired")
        self.store.append_audit(
            actor=actor, action="agent.retired", object_ref=f"agent:{agent_id}",
            detail={"reason": reason}, at=utc_iso(self.clock()),
        )
        return updated

    def new_version(self, agent_id: str, version: str, *, owner_user: str) -> dict[str, Any]:
        """A new definition restarts in shadow, even if the old one was certified."""
        return self.register(agent_id, version=version, owner_user=owner_user,
                             definition={"office": agent_id, "restarted": True})


def autonomy_level_for(registry: AgentRegistry, agent_id: str) -> str:
    entry = registry.get(agent_id)
    if entry is None:
        return "A1"
    if entry.get("suspended"):
        return "A0"
    return str(entry.get("level") or "A1")


def scorecards(store: Store) -> list[Scorecard]:
    """Per-agent scorecard from the proposal table. Numbers only, no judgement."""
    proposals = store.list_proposals(limit=10000)
    by_agent: dict[str, list[dict[str, Any]]] = {}
    for p in proposals:
        by_agent.setdefault(p.get("agent_id") or "unknown", []).append(p)
    gaps = store.list_gaps(limit=5000)
    gap_counts: dict[str, int] = {}
    for g in gaps:
        gap_counts[g["agent_id"]] = gap_counts.get(g["agent_id"], 0) + 1
    out: list[Scorecard] = []
    for agent_id, rows in sorted(by_agent.items()):
        accepted = sum(1 for r in rows if r["status"] == "executed")
        rejected = sum(1 for r in rows if r["status"] == "rejected")
        pending = sum(1 for r in rows if r["status"] == "pending")
        decided = accepted + rejected
        card = Scorecard(
            agent_id=agent_id,
            proposals=len(rows),
            accepted=accepted,
            rejected=rejected,
            pending=pending,
            acceptance_rate=round(accepted / decided, 4) if decided else None,
            gaps=gap_counts.get(agent_id, 0),
        )
        out.append(card)
    return out
