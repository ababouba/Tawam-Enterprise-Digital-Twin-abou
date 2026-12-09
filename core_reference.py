"""core_reference.py - VERIFIED reference implementation of the riskiest part of the system.

Run:  pip install "langgraph>=1.2.25,<2" "langgraph-checkpoint-sqlite>=3.1,<4" \
                  "pydantic>=2.10,<3" "pyyaml>=6" "pytest>=8"
      pytest -q core_reference.py          (needs catalog.yaml in the same folder)

It is one file only to keep the hand-over small. In the repository, split it as:
  section 1 -> src/tawam/contracts.py      section 3 -> src/tawam/policy.py
  section 2 -> src/tawam/bdi/engine.py     section 4 -> src/tawam/runtime/graph.py
  section 5 -> tests/
Keep behaviour and tests; extend them, never weaken them.
SPDX-License-Identifier: Apache-2.0
"""
import operator
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from enum import StrEnum
from pathlib import Path
from typing import Any, Callable, Literal, Protocol, TypedDict

import pytest
import yaml
from langgraph.checkpoint.memory import InMemorySaver
from langgraph.checkpoint.sqlite import SqliteSaver
from langgraph.graph import END, START, StateGraph
from langgraph.types import Command, interrupt
from pydantic import AwareDatetime, BaseModel, ConfigDict, Field

CATALOG = Path(__file__).with_name("catalog.yaml")



# ==========================================================================
# SECTION 1 - CONTRACTS (normative)
# ==========================================================================
Scalar = bool | int | float | str


class Frozen(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")


class ObjectRef(Frozen):
    type: str
    id: str
    role: str | None = None


class Event(Frozen):
    """Immutable fact. Unique on (source, event_id). Object-centric: one event, many objects."""
    event_id: str = Field(min_length=1)
    source: str = Field(min_length=1)
    type: str = Field(pattern=r"^[a-z_]+\.[a-z_]+\.[a-z_]+$")
    occurred_at: AwareDatetime          # when it happened
    recorded_at: AwareDatetime          # when the twin learned it
    lifecycle: Literal["instant", "start", "complete", "suspend", "resume"] = "instant"
    objects: tuple[ObjectRef, ...] = Field(min_length=1)
    actor_ref: str | None = None        # pseudonym, never a name
    data: dict[str, Any] = Field(default_factory=dict)
    schema_version: int = 1


class Belief(Frozen):
    subject: str                        # "<scope>:<id>", e.g. "machine:M-03"
    name: str
    value: Scalar
    as_of: AwareDatetime
    ttl_seconds: int = Field(gt=0)      # after this the belief is UNKNOWN, not False
    source: str
    confidence: float = Field(default=1.0, ge=0, le=1)


Condition = tuple[str, Literal["==", "!=", ">", ">=", "<", "<="], Scalar]


class Step(Frozen):
    action: str
    params: dict[str, Any] = Field(default_factory=dict)


class Plan(Frozen):
    id: str
    goal: str
    context: tuple[Condition, ...] = ()
    steps: tuple[Step, ...] = Field(min_length=1)
    preference: int = 0


class Label(Frozen):
    en: str
    ar: str
    zh: str


class Goal(Frozen):
    id: str
    name: Label
    scope: str
    kind: Literal["maintain", "achieve"]
    priority: int = Field(ge=0, le=100)
    when: tuple[Condition, ...]
    satisfied_when: tuple[Condition, ...]


class Proposal(Frozen):
    """What an agent asks to do. The agent never does it itself."""
    id: str                             # also the idempotency key
    agent_id: str
    subject: str
    action: str
    params: dict[str, Any] = Field(default_factory=dict)
    amount: float = 0.0
    reason: dict[str, Any]              # goal, plan, beliefs used
    preconditions: tuple[Condition, ...] = ()


# ==========================================================================
# SECTION 2 - BDI CORE (deterministic: no LLM, no I/O in the engine, no clock)
# ==========================================================================
OPS = {"==": operator.eq, "!=": operator.ne, ">": operator.gt,
       ">=": operator.ge, "<": operator.lt, "<=": operator.le}


class BeliefBase:
    def __init__(self) -> None:
        self._beliefs: dict[tuple[str, str], Belief] = {}

    def revise(self, b: Belief) -> bool:
        """Late or out-of-order observations never overwrite newer ones."""
        key = (b.subject, b.name)
        old = self._beliefs.get(key)
        if old and old.as_of >= b.as_of:
            return False
        self._beliefs[key] = b
        return True

    def get(self, subject: str, name: str, now: datetime) -> Belief | None:
        b = self._beliefs.get((subject, name))
        if b is None or b.as_of + timedelta(seconds=b.ttl_seconds) < now:
            return None
        return b

    def subjects(self, scope: str) -> list[str]:
        return sorted({s for s, _ in self._beliefs if s.split(":", 1)[0] == scope})

    def holds(self, subject: str, conditions, now: datetime) -> bool | None:
        """Three-valued AND: False beats unknown; unknown beats True."""
        unknown = False
        for name, op, expected in conditions:
            b = self.get(subject, name, now)
            if b is None:
                unknown = True
            elif not OPS[op](b.value, expected):
                return False
        return None if unknown else True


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
TRANSITIONS: dict[State, set[State]] = {
    S.ADOPTED: {S.ACTIVE, S.ACHIEVED, S.DROPPED},
    S.ACTIVE: {S.AWAITING_APPROVAL, S.WAITING_EVENT, S.SUSPENDED, S.ACHIEVED, S.FAILED, S.DROPPED},
    S.AWAITING_APPROVAL: {S.ACTIVE, S.SUSPENDED, S.ACHIEVED, S.DROPPED},
    S.WAITING_EVENT: {S.ACTIVE, S.SUSPENDED, S.ACHIEVED, S.FAILED, S.DROPPED},
    S.SUSPENDED: {S.ACTIVE, S.ACHIEVED, S.DROPPED},
    S.ACHIEVED: set(), S.FAILED: set(), S.DROPPED: set(),
}
TERMINAL = {s for s, nxt in TRANSITIONS.items() if not nxt}


@dataclass
class Intention:
    id: str
    agent_id: str
    subject: str
    goal: Goal
    plan: Plan
    state: State = State.ADOPTED
    history: list[tuple[State, str]] = field(default_factory=list)

    def to(self, new: State, why: str) -> None:
        if new not in TRANSITIONS[self.state]:
            raise ValueError(f"illegal transition {self.state} -> {new}")
        self.state = new
        self.history.append((new, why))


class BDIAgent:
    def __init__(self, agent_id: str, goals: list[Goal], plans: list[Plan]) -> None:
        self.agent_id = agent_id
        self.goals = sorted(goals, key=lambda g: (-g.priority, g.id))
        self.plans = plans
        self.beliefs = BeliefBase()
        self.intentions: list[Intention] = []
        self._seq = 0

    def live(self, goal_id: str, subject: str) -> Intention | None:
        return next((i for i in self.intentions if i.goal.id == goal_id
                     and i.subject == subject and i.state not in TERMINAL), None)

    def reconsider(self, now: datetime) -> None:
        """Commitment rule: success and loss of motive are judged from beliefs, never from
        'the plan steps ran'. Unknown keeps the commitment unchanged."""
        for i in self.intentions:
            if i.state in TERMINAL:
                continue
            if self.beliefs.holds(i.subject, i.goal.satisfied_when, now) is True:
                i.to(State.ACHIEVED, "satisfaction condition holds")
            elif i.goal.kind == "achieve" and self.beliefs.holds(i.subject, i.goal.when, now) is False:
                i.to(State.DROPPED, "motivating condition no longer holds")

    def deliberate(self, now: datetime) -> list[Intention]:
        """Maintain goals have hysteresis: they start on `when` and end on `satisfied_when`."""
        self.reconsider(now)
        adopted = []
        for goal in self.goals:
            for subject in self.beliefs.subjects(goal.scope):
                if self.live(goal.id, subject):
                    continue
                if self.beliefs.holds(subject, goal.when, now) is not True:
                    continue
                if self.beliefs.holds(subject, goal.satisfied_when, now) is True:
                    continue
                options = [p for p in self.plans if p.goal == goal.id
                           and self.beliefs.holds(subject, p.context, now) is True]
                if not options:
                    continue
                plan = min(options, key=lambda p: (-p.preference, p.id))
                self._seq += 1
                intention = Intention(f"{self.agent_id}-{self._seq}", self.agent_id,
                                      subject, goal, plan)
                self.intentions.append(intention)
                adopted.append(intention)
        return adopted

def load_catalog(path: Path = CATALOG) -> dict:
    return yaml.safe_load(path.read_text(encoding="utf-8"))


def load_agent(department_id: str, catalog: dict | None = None) -> BDIAgent:
    data = catalog or load_catalog()
    dept = next(d for d in data["departments"] if d["id"] == department_id)
    return BDIAgent(department_id, [Goal(**g) for g in dept["goals"]],
                    [Plan(**p) for p in dept["plans"]])


# ==========================================================================
# SECTION 3 - POLICY
# ==========================================================================
LEVELS = ["A0", "A1", "A2", "A3", "A4"]


@dataclass(frozen=True)
class Decision:
    outcome: str                 # forbidden | observe | recommend | draft | approval | execute
    approver_role: str | None = None


class Policy:
    def __init__(self, raw: dict) -> None:
        self.raw = raw

    def decide(self, action: str, agent_level: str, amount: float = 0.0) -> Decision:
        if action in self.raw["forbidden"]:
            return Decision("forbidden")
        rule = self.raw["actions"].get(action, self.raw["default"])
        level = min(LEVELS.index(rule["max_level"]), LEVELS.index(agent_level),
                    LEVELS.index(self.raw["tenant_ceiling"]))
        # alerts, recommendations and simulations change nothing outside the twin
        if action in ("alert.raise", "recommendation.create", "simulation.run") and level >= 1:
            return Decision("execute")
        if level == 0:
            return Decision("observe")
        if level == 1:
            return Decision("recommend")
        if level == 2:
            return Decision("draft")
        if level == 4 and rule.get("reversible"):
            return Decision("execute")
        role = rule.get("approver")
        if role is None:
            return Decision("recommend")
        if "escalate_over" in rule and amount > rule["escalate_over"]:
            role = rule["escalate_to"]
        return Decision("approval", role)


# ==========================================================================
# SECTION 4 - GOVERNED EXECUTION (LangGraph)
# ==========================================================================
class Executor(Protocol):
    """The ONLY component that writes outside the twin. Must be idempotent on `key`."""
    def execute(self, key: str, action: str, params: dict) -> str: ...


class MemoryExecutor:
    def __init__(self) -> None:
        self.done: dict[str, tuple[str, dict]] = {}

    def execute(self, key: str, action: str, params: dict) -> str:
        self.done.setdefault(key, (action, params))
        return f"ref-{key}"


class RunState(TypedDict, total=False):
    proposal: dict
    agent_level: str
    approver_role: str
    outcome: str
    approval: dict
    error: str
    result_ref: str


def build_graph(policy: Policy, executor: Executor, beliefs: BeliefBase,
                clock: Callable[[], datetime], checkpointer):
    def check_policy(state: RunState) -> RunState:
        p = Proposal.model_validate(state["proposal"])
        d = policy.decide(p.action, state["agent_level"], p.amount)
        return {"outcome": d.outcome, "approver_role": d.approver_role or ""}

    def approval(state: RunState) -> RunState:
        # RULE: nothing with side effects before interrupt(): the node re-runs on resume.
        answer = interrupt({"proposal": state["proposal"], "role": state["approver_role"],
                            "error": state.get("error", "")})
        if answer.get("role") != state["approver_role"]:
            return {"error": "wrong_role", "outcome": "approval"}
        if answer.get("user") == state["proposal"]["agent_id"]:
            return {"error": "self_approval", "outcome": "approval"}
        outcome = "approved" if answer.get("approve") is True else "rejected"
        return {"approval": answer, "outcome": outcome, "error": ""}

    def revalidate(state: RunState) -> RunState:
        p = Proposal.model_validate(state["proposal"])
        ok = beliefs.holds(p.subject, p.preconditions, clock())
        return {"outcome": "approved" if ok is True else "stale"}

    def execute(state: RunState) -> RunState:
        p = state["proposal"]
        return {"result_ref": executor.execute(p["id"], p["action"], p["params"]),
                "outcome": "executed"}

    g = StateGraph(RunState)
    g.add_node("check_policy", check_policy)
    g.add_node("approval", approval)
    g.add_node("revalidate", revalidate)
    g.add_node("execute", execute)
    g.add_edge(START, "check_policy")
    # forbidden / observe / recommend / draft end here; the service layer records them
    g.add_conditional_edges("check_policy", lambda s: s["outcome"],
                            {"approval": "approval", "execute": "revalidate",
                             "forbidden": END, "observe": END, "recommend": END, "draft": END})
    g.add_conditional_edges("approval", lambda s: s["outcome"],
                            {"approval": "approval", "approved": "revalidate", "rejected": END})
    g.add_conditional_edges("revalidate", lambda s: s["outcome"],
                            {"approved": "execute", "stale": END})
    g.add_edge("execute", END)
    return g.compile(checkpointer=checkpointer)


# ==========================================================================
# SECTION 5 - ACCEPTANCE TESTS
# ==========================================================================
T0 = datetime(2027, 1, 4, 8, tzinfo=UTC)
M = "machine:M-03"


def belief(name, value, at=T0, subject=M, ttl=3600):
    return Belief(subject=subject, name=name, value=value, as_of=at, ttl_seconds=ttl, source="test")


def agent_with(**values):
    a = load_agent("maintenance")
    for name, value in values.items():
        a.beliefs.revise(belief(name, value))
    return a


def test_catalogue_drives_plan_choice():
    [i] = agent_with(vibration_mm_s=9.0, spare_on_hand=0, spare_on_order=0).deliberate(T0)
    assert i.plan.id == "maintenance.order_spare"
    [j] = agent_with(vibration_mm_s=9.0, spare_on_hand=2).deliberate(T0)
    assert j.plan.id == "maintenance.request_window"


def test_unknown_is_not_false_and_stale_data_triggers_nothing():
    assert agent_with(vibration_mm_s=9.0).deliberate(T0) == []          # spares unknown
    a = agent_with(vibration_mm_s=9.0, spare_on_hand=2)
    assert a.deliberate(T0 + timedelta(hours=2)) == []                   # expired


def test_late_observation_does_not_overwrite():
    a = agent_with(vibration_mm_s=9.0)
    assert not a.beliefs.revise(belief("vibration_mm_s", 1.0, T0 - timedelta(minutes=5)))
    assert a.beliefs.get(M, "vibration_mm_s", T0).value == 9.0


def test_one_intention_per_goal_subject_and_achieved_only_by_evidence():
    a = agent_with(vibration_mm_s=9.0, spare_on_hand=2)
    [i] = a.deliberate(T0)
    assert a.deliberate(T0) == []
    i.to(State.ACTIVE, "start")
    a.beliefs.revise(belief("vibration_mm_s", 6.0, T0 + timedelta(minutes=1)))
    a.reconsider(T0 + timedelta(minutes=1))
    assert i.state is State.ACTIVE                                       # hysteresis band
    a.beliefs.revise(belief("vibration_mm_s", 3.0, T0 + timedelta(minutes=2)))
    a.reconsider(T0 + timedelta(minutes=2))
    assert i.state is State.ACHIEVED


def test_state_machine_is_complete():
    assert set(TRANSITIONS) == set(State)
    reach = set(TERMINAL)
    for _ in State:
        reach |= {s for s, nxt in TRANSITIONS.items() if nxt & reach}
    assert reach == set(State)
    [i] = agent_with(vibration_mm_s=9.0, spare_on_hand=2).deliberate(T0)
    with pytest.raises(ValueError):
        i.to(State.FAILED, "never started")


# ---------- governed execution ----------
CFG = {"configurable": {"thread_id": "p-1"}}


def proposal(**over):
    base = dict(id="p-1", agent_id="maintenance", subject=M, action="purchasing.requisition.create",
                params={"item": "bearing", "qty": 2}, amount=120.0,
                reason={"goal": "maintenance.protect_availability"},
                preconditions=(("spare_on_hand", "==", 0),))
    return Proposal(**(base | over)).model_dump(mode="json")


def setup(saver=None):
    beliefs = agent_with(spare_on_hand=0).beliefs
    ex = MemoryExecutor()
    policy = Policy(load_catalog()["policy"])
    return build_graph(policy, ex, beliefs, lambda: T0, saver or InMemorySaver()), ex, beliefs


def start(graph, level="A3", **over):
    return graph.invoke({"proposal": proposal(**over), "agent_level": level}, CFG)


def answer(graph, approve=True, role="purchasing_manager", user="u-17"):
    return graph.invoke(Command(resume={"approve": approve, "role": role, "user": user}), CFG)


def test_pauses_then_executes_exactly_once():
    g, ex, _ = setup()
    assert "__interrupt__" in start(g) and ex.done == {}
    assert answer(g)["outcome"] == "executed"
    answer(g)                                                            # duplicate click
    assert list(ex.done) == ["p-1"]


def test_reject_wrong_role_and_self_approval():
    g, ex, _ = setup()
    start(g)
    assert "__interrupt__" in answer(g, role="sales_manager")
    assert "__interrupt__" in answer(g, user="maintenance")
    assert answer(g, approve=False)["outcome"] == "rejected" and ex.done == {}


def test_world_changed_while_waiting():
    g, ex, beliefs = setup()
    start(g)
    beliefs.revise(belief("spare_on_hand", 4, T0 + timedelta(seconds=1)))
    assert answer(g)["outcome"] == "stale" and ex.done == {}


@pytest.mark.parametrize("level,action,outcome", [
    ("A1", "purchasing.requisition.create", "recommend"),   # agent still on probation
    ("A3", "finance.payment.release", "forbidden"),
    ("A3", "something.unknown", "recommend"),
])
def test_policy_limits(level, action, outcome):
    g, ex, _ = setup()
    assert start(g, level=level, action=action)["outcome"] == outcome and ex.done == {}


def test_large_amount_escalates():
    g, _, _ = setup()
    [pause] = start(g, amount=9000.0)["__interrupt__"]
    assert pause.value["role"] == "finance_manager"


def test_approval_survives_process_restart(tmp_path):
    db = str(tmp_path / "cp.sqlite")
    with SqliteSaver.from_conn_string(db) as saver:
        start(setup(saver)[0])
    with SqliteSaver.from_conn_string(db) as saver:
        g, ex, _ = setup(saver)
        assert answer(g)["outcome"] == "executed" and len(ex.done) == 1


# ---------- catalogue integrity ----------
def test_catalogue_is_consistent():
    cat = load_catalog()
    policy, depts = cat["policy"], cat["departments"]
    known = set(policy["actions"])
    emitted = {e for d in depts for e in d["emits"]}
    assert len({d["id"] for d in depts}) == len(depts) == 18
    for d in depts:
        for label in [d["name"], d["mission"], *d["units"], *[k["name"] for k in d["kpis"]]]:
            Label(**label)
        agent = load_agent(d["id"], cat)
        declared = {(b["scope"], b["name"]) for b in d["beliefs"]}
        assert set(d["consumes"]) <= emitted, d["id"]
        for goal in agent.goals:
            plans = [p for p in agent.plans if p.goal == goal.id]
            assert plans, goal.id
            conditions = [*goal.when, *goal.satisfied_when, *[c for p in plans for c in p.context]]
            assert {(goal.scope, c[0]) for c in conditions} <= declared, goal.id
            for step in (s for p in plans for s in p.steps):
                assert step.action in known and step.action not in policy["forbidden"], step.action
    for rule in policy["actions"].values():
        assert rule.get("approver") in {None, *policy["roles"]}
