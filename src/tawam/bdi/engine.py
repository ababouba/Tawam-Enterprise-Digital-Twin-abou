"""Belief revision, intention lifecycle and the deliberation cycle.

SPDX-License-Identifier: Apache-2.0

The cycle is inspired by the procedural reasoning system (PRS) tradition (Bratman's
commitment theory made operational): reconsider only when something changed, adopt at
most one intention per goal and subject, and run one step per cycle. It costs no tokens.
"""

from __future__ import annotations

import operator
from collections.abc import Iterable, Sequence
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from enum import StrEnum
from typing import Any

from tawam.contracts import Belief, Condition, Goal, Plan, Scalar

OPS: dict[str, Any] = {
    "==": operator.eq,
    "!=": operator.ne,
    ">": operator.gt,
    ">=": operator.ge,
    "<": operator.lt,
    "<=": operator.le,
}


class State(StrEnum):
    ADOPTED = "adopted"
    ACTIVE = "active"
    AWAITING_APPROVAL = "awaiting_approval"
    WAITING_EVENT = "waiting_event"
    SUSPENDED = "suspended"
    ACHIEVED = "achieved"
    FAILED = "failed"
    DROPPED = "dropped"


S = State
#: The complete state machine. Any move not listed is a programming error, not a state.
TRANSITIONS: dict[State, set[State]] = {
    S.ADOPTED: {S.ACTIVE, S.ACHIEVED, S.DROPPED},
    S.ACTIVE: {S.AWAITING_APPROVAL, S.WAITING_EVENT, S.SUSPENDED, S.ACHIEVED, S.FAILED, S.DROPPED},
    S.AWAITING_APPROVAL: {S.ACTIVE, S.SUSPENDED, S.ACHIEVED, S.DROPPED, S.FAILED},
    S.WAITING_EVENT: {S.ACTIVE, S.SUSPENDED, S.ACHIEVED, S.FAILED, S.DROPPED},
    S.SUSPENDED: {S.ACTIVE, S.ACHIEVED, S.DROPPED},
    S.ACHIEVED: set(),
    S.FAILED: set(),
    S.DROPPED: set(),
}
TERMINAL: set[State] = {s for s, nxt in TRANSITIONS.items() if not nxt}


def check_transitions_complete() -> None:
    """Rail guard used by tests: every state is reachable from a terminal state backwards."""
    assert set(TRANSITIONS) == set(State), "state machine does not mention every state"
    reach: set[State] = set(TERMINAL)
    for _ in State:
        reach |= {s for s, nxt in TRANSITIONS.items() if nxt & reach}
    assert reach == set(State), f"unreachable states: {set(State) - reach}"


def compare(value: Scalar, op: str, expected: Scalar) -> bool:
    return bool(OPS[op](value, expected))


class BeliefBase:
    """Beliefs keyed by (subject, name).

    ``revise`` keeps the newest observation. ``get`` returns ``None`` for a missing or an
    expired belief — the caller must then treat the answer as UNKNOWN.
    """

    __slots__ = ("_beliefs",)

    def __init__(self, beliefs: Iterable[Belief] = ()) -> None:
        self._beliefs: dict[tuple[str, str], Belief] = {}
        for b in beliefs:
            self.revise(b)

    # -- writing -----------------------------------------------------------
    def revise(self, belief: Belief) -> bool:
        """Store if newer than what we hold. Returns True when the store changed."""
        key = (belief.subject, belief.name)
        old = self._beliefs.get(key)
        if old is not None and old.as_of >= belief.as_of:
            return False
        self._beliefs[key] = belief
        return True

    def clear(self) -> None:
        self._beliefs.clear()

    # -- reading -----------------------------------------------------------
    def get(self, subject: str, name: str, now: datetime) -> Belief | None:
        b = self._beliefs.get((subject, name))
        if b is None or not b.is_fresh(now):
            return None
        return b

    def value(self, subject: str, name: str, now: datetime) -> Scalar | None:
        b = self.get(subject, name, now)
        return None if b is None else b.value

    def subjects(self, scope: str) -> list[str]:
        return sorted({s for s, _ in self._beliefs if s.split(":", 1)[0] == scope})

    def names(self, subject: str) -> list[str]:
        return sorted(n for s, n in self._beliefs if s == subject)

    def fresh(self, now: datetime) -> list[Belief]:
        out = [b for b in self._beliefs.values() if b.is_fresh(now)]
        return sorted(out, key=lambda b: (b.subject, b.name))

    def stale(self, now: datetime) -> list[Belief]:
        out = [b for b in self._beliefs.values() if not b.is_fresh(now)]
        return sorted(out, key=lambda b: (b.subject, b.name))

    def holds(self, subject: str, conditions: Sequence[Condition], now: datetime) -> bool | None:
        """Three-valued AND over ``conditions``: False beats unknown, unknown beats True."""
        if not conditions:
            return True
        unknown = False
        for name, op, expected in conditions:
            b = self.get(subject, name, now)
            if b is None:
                unknown = True
                continue
            if not compare(b.value, op, expected):
                return False
        return None if unknown else True

    def snapshot(self, now: datetime) -> list[dict[str, Any]]:
        return [
            {
                "subject": b.subject,
                "name": b.name,
                "value": b.value,
                "as_of": b.as_of.isoformat(),
                "ttl_seconds": b.ttl_seconds,
                "source": b.source,
                "confidence": b.confidence,
            }
            for b in self.fresh(now)
        ]

    def __len__(self) -> int:  # number of stored beliefs, fresh or not
        return len(self._beliefs)

    def __contains__(self, item: object) -> bool:
        return isinstance(item, tuple) and item in self._beliefs  # type: ignore[operator]


def holds(beliefs: BeliefBase, subject: str, conditions: Sequence[Condition],
          now: datetime) -> bool | None:
    return beliefs.holds(subject, conditions, now)


def revise_many(base: BeliefBase, beliefs: Iterable[Belief]) -> int:
    """Revise a batch; returns how many actually changed the store."""
    return sum(1 for b in beliefs if base.revise(b))


@dataclass
class Intention:
    """A committed plan instance.

    ``history`` is the audit trail of the commitment: every state, why, and when (a
    monotonic cycle counter supplied by the caller keeps the engine clock-free).
    """

    id: str
    agent_id: str
    subject: str
    goal: Goal
    plan: Plan
    state: State = State.ADOPTED
    step: int = 0
    cycle: int = 0
    version: int = 1
    history: list[tuple[State, str]] = field(default_factory=list)
    plan_history: list[str] = field(default_factory=list)
    waiting_until: datetime | None = None
    failed_plans: set[str] = field(default_factory=set)
    claim: tuple[str, datetime, datetime, float] | None = None
    proposal_id: str | None = None
    detail: dict[str, Any] = field(default_factory=dict)

    def __post_init__(self) -> None:
        if not self.plan_history:
            self.plan_history.append(self.plan.id)

    def to(self, new: State, why: str, at: datetime | None = None) -> None:
        if new not in TRANSITIONS[self.state]:
            raise ValueError(f"illegal transition {self.state} -> {new}: {why}")
        self.state = new
        self.version += 1
        self.history.append((new, why))
        if new in TERMINAL:
            self.waiting_until = None
        if at is not None:
            self.detail.setdefault("touched_at", at.isoformat())

    def switch_plan(self, plan: Plan, why: str) -> None:
        """Same intention, new plan. Only legal while it can still act."""
        if self.state in TERMINAL:
            raise ValueError("cannot switch the plan of a finished intention")
        self.failed_plans.add(self.plan.id)
        self.plan = plan
        self.plan_history.append(plan.id)
        self.step = 0
        self.version += 1
        self.detail.setdefault("plan_switches", 0)
        self.detail["plan_switches"] = int(self.detail["plan_switches"]) + 1
        self.history.append((self.state, f"plan switch: {why}"))

    @property
    def current_step(self) -> int:
        return self.step

    @property
    def is_live(self) -> bool:
        return self.state not in TERMINAL

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "agent_id": self.agent_id,
            "subject": self.subject,
            "goal": self.goal.id,
            "goal_name": self.goal.name.model_dump(),
            "plan": self.plan.id,
            "state": str(self.state),
            "step": self.step,
            "steps_total": len(self.plan.steps),
            "version": self.version,
            "plan_history": list(self.plan_history),
            "history": [[str(s), why] for s, why in self.history],
            "waiting_until": self.waiting_until.isoformat() if self.waiting_until else None,
            "proposal_id": self.proposal_id,
            "detail": self.detail,
        }


@dataclass
class Adoption:
    """Outcome of a deliberation pass, for the runtime to persist."""

    adopted: list[Intention] = field(default_factory=list)
    achieved: list[Intention] = field(default_factory=list)
    dropped: list[Intention] = field(default_factory=list)
    capability_gaps: list[tuple[str, str, str]] = field(default_factory=list)  # goal,subject,why


class BDIAgent:
    """One office's mind. Deterministic: same beliefs + same now = same intentions."""

    def __init__(
        self,
        agent_id: str,
        goals: Sequence[Goal],
        plans: Sequence[Plan],
        *,
        cool_down_seconds: int = 0,
        max_live_intentions: int = 24,
    ) -> None:
        self.agent_id = agent_id
        # priority order is part of the specification: high priority first, id as tie-break
        self.goals = sorted(goals, key=lambda g: (-g.priority, g.id))
        self.plans = sorted(plans, key=lambda p: (-p.preference, p.id))
        self.beliefs = BeliefBase()
        self.intentions: list[Intention] = []
        self.cool_down_seconds = cool_down_seconds
        self.max_live_intentions = max_live_intentions
        self._seq = 0
        self._cool_down: dict[tuple[str, str], datetime] = {}
        self.capability_gaps: list[dict[str, Any]] = []

    # -- bookkeeping -------------------------------------------------------
    def live(self, goal_id: str, subject: str) -> Intention | None:
        return next(
            (
                i
                for i in self.intentions
                if i.goal.id == goal_id and i.subject == subject and i.is_live
            ),
            None,
        )

    def live_intentions(self) -> list[Intention]:
        return [i for i in self.intentions if i.is_live]

    def find(self, intention_id: str) -> Intention | None:
        return next((i for i in self.intentions if i.id == intention_id), None)

    def last_finished(self, goal_id: str, subject: str) -> Intention | None:
        for i in reversed(self.intentions):
            if i.goal.id == goal_id and i.subject == subject and not i.is_live:
                return i
        return None

    def _in_cool_down(self, goal_id: str, subject: str, now: datetime) -> bool:
        until = self._cool_down.get((goal_id, subject))
        return until is not None and now < until

    # -- the cycle ---------------------------------------------------------
    def reconsider(self, now: datetime) -> list[Intention]:
        """Judge existing commitments from beliefs. Never from 'the steps ran'."""
        changed: list[Intention] = []
        for i in list(self.intentions):
            if not i.is_live:
                continue
            if self.beliefs.holds(i.subject, i.goal.satisfied_when, now) is True:
                i.to(State.ACHIEVED, "satisfaction condition holds")
                self._cool_down[(i.goal.id, i.subject)] = now + timedelta(
                    seconds=self.cool_down_seconds
                )
                changed.append(i)
            elif (
                i.goal.kind == "achieve"
                and self.beliefs.holds(i.subject, i.goal.when, now) is False
            ):
                i.to(State.DROPPED, "motivating condition no longer holds")
                self._cool_down[(i.goal.id, i.subject)] = now + timedelta(
                    seconds=self.cool_down_seconds
                )
                changed.append(i)
        return changed

    def applicable_plans(self, goal: Goal, subject: str, now: datetime,
                         exclude: set[str] | None = None) -> list[Plan]:
        exclude = exclude or set()
        return [
            p
            for p in self.plans
            if p.goal == goal.id
            and p.id not in exclude
            and self.beliefs.holds(subject, p.context, now) is True
        ]

    def deliberate(self, now: datetime, *,
                   subjects: Sequence[str] | None = None) -> list[Intention]:
        """Reconsider, then adopt. Returns only the newly adopted intentions.

        ``subjects`` limits the pass to subjects touched by new events, which is how the
        runtime keeps a cycle cheap: an office with 2000 machines does not re-scan them
        because one arrived.
        """
        self.reconsider(now)
        adopted: list[Intention] = []
        if len(self.live_intentions()) >= self.max_live_intentions:
            return adopted
        for goal in self.goals:
            for subject in self._candidate_subjects(goal, now, subjects):
                if self.live(goal.id, subject):
                    continue
                if self._in_cool_down(goal.id, subject, now):
                    continue
                if self.beliefs.holds(subject, goal.when, now) is not True:
                    continue
                if self.beliefs.holds(subject, goal.satisfied_when, now) is True:
                    continue
                options = self.applicable_plans(goal, subject, now)
                if not options:
                    self._record_gap(goal, subject, "no plan context holds", now)
                    continue
                plan = options[0]
                failed = self.last_finished(goal.id, subject)
                if (
                    failed is not None
                    and failed.state is State.FAILED
                    and failed.plan.id == plan.id
                ):
                    # SPEC 6: a failed intention may not be re-adopted with the same plan
                    self._record_gap(goal, subject, "same plan already failed", now)
                    continue
                self._seq += 1
                intention = Intention(
                    f"{self.agent_id}-{self._seq}",
                    self.agent_id,
                    subject,
                    goal,
                    plan,
                )
                intention.detail["adopted_at"] = now.isoformat()
                self.intentions.append(intention)
                adopted.append(intention)
                if len(self.live_intentions()) >= self.max_live_intentions:
                    return adopted
        return adopted

    def _candidate_subjects(self, goal: Goal, now: datetime,
                            subjects: Sequence[str] | None) -> list[str]:
        if subjects is None:
            return self.beliefs.subjects(goal.scope)
        wanted = set(subjects)
        return [s for s in self.beliefs.subjects(goal.scope) if s in wanted]

    def _record_gap(self, goal: Goal, subject: str, why: str, now: datetime) -> None:
        gap = {
            "goal": goal.id,
            "subject": subject,
            "reason": why,
            "at": now.isoformat(),
            "agent_id": self.agent_id,
        }
        # a gap is recorded once per (goal, subject, reason) per process to avoid noise
        key = (goal.id, subject, why)
        if any((g["goal"], g["subject"], g["reason"]) == key for g in self.capability_gaps):
            return
        self.capability_gaps.append(gap)

    # -- views -------------------------------------------------------------
    def mind(self, now: datetime) -> dict[str, Any]:
        """What the twin office sees of this agent: beliefs, desires, intentions, gaps."""
        return {
            "agent_id": self.agent_id,
            "beliefs": self.beliefs.snapshot(now),
            "stale_beliefs": [
                {"subject": b.subject, "name": b.name, "as_of": b.as_of.isoformat()}
                for b in self.beliefs.stale(now)
            ],
            "desires": [
                {
                    "id": g.id,
                    "name": g.name.model_dump(),
                    "scope": g.scope,
                    "kind": g.kind,
                    "priority": g.priority,
                    "active_for": [
                        s
                        for s in self.beliefs.subjects(g.scope)
                        if self.beliefs.holds(s, g.when, now) is True
                    ],
                }
                for g in self.goals
            ],
            "intentions": [i.to_dict() for i in self.intentions],
            "capability_gaps": list(self.capability_gaps),
        }
