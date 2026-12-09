"""Step execution, waiting states and plan switching inside a commitment.

SPDX-License-Identifier: Apache-2.0

This is the part of the engine that the reference implementation left for later (SPEC 6,
feature F-302). The rules it encodes:

* One step is attempted per cycle. Nothing runs ahead of the evidence.
* A step is not "done" because the action was requested: it is done when its outcome is
  reported. Until then the intention waits for an event, with a deadline.
* When every step of a plan has run but ``satisfied_when`` still does not hold, the
  intention goes to ``waiting_event``. On fresh beliefs it may return to ``active`` with
  the next applicable plan of the same goal, recorded in the plan history.
* No applicable plan, a deadline, or a retry budget exhausted means FAILED plus an alert
  reason. The twin office records it as a capability gap.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from enum import StrEnum
from typing import Any

from tawam.bdi.engine import BDIAgent, Intention, State
from tawam.contracts import Plan


class StepOutcome(StrEnum):
    """What running one step told us. The runtime maps these to state moves."""

    STARTED = "started"  # an effect is now pending (approval, execution, event)
    COMPLETED = "completed"  # the step finished and needs no wait
    WAITING = "waiting"  # the step is waiting for an external event, deadline set
    RETRY = "retry"  # a transient failure; try the same step again, capped
    FAILED = "failed"  # this plan cannot continue


@dataclass
class StepResult:
    outcome: StepOutcome
    detail: dict[str, Any]
    retry_after_seconds: int = 0

    @staticmethod
    def started(**detail: Any) -> StepResult:
        return StepResult(StepOutcome.STARTED, detail)

    @staticmethod
    def completed(**detail: Any) -> StepResult:
        return StepResult(StepOutcome.COMPLETED, detail)

    @staticmethod
    def waiting(**detail: Any) -> StepResult:
        return StepResult(StepOutcome.WAITING, detail)

    @staticmethod
    def retry(after: int = 30, **detail: Any) -> StepResult:
        return StepResult(StepOutcome.RETRY, detail, after)

    @staticmethod
    def failed(**detail: Any) -> StepResult:
        return StepResult(StepOutcome.FAILED, detail)


def retry_delay(attempt: int, base_seconds: int = 30, cap_seconds: int = 600,
                jitter: float = 0.0) -> int:
    """Exponential back-off, jitter added BEFORE the cap so the cap is never exceeded."""
    delay = base_seconds * (2 ** max(0, attempt - 1))
    delay = delay * (1.0 + jitter)
    return int(min(delay, cap_seconds))


def next_applicable_plan(agent: BDIAgent, intention: Intention, now: datetime) -> Plan | None:
    """The next plan of the same goal whose context holds, skipping ones already tried."""
    exclude = set(intention.failed_plans) | {intention.plan.id}
    options = agent.applicable_plans(intention.goal, intention.subject, now, exclude=exclude)
    return options[0] if options else None


def can_switch_plan(agent: BDIAgent, intention: Intention, now: datetime) -> bool:
    return next_applicable_plan(agent, intention, now) is not None


def advance(
    agent: BDIAgent,
    intention: Intention,
    now: datetime,
    *,
    max_retries: int = 3,
    waiting_seconds: int = 900,
) -> StepResult | None:
    """Move one intention forward by exactly one step.

    Returns ``None`` when the intention is not in a state that may act (still adopted,
    awaiting approval, waiting for an event before its deadline, suspended or finished).
    The caller performs the side effect; this function only decides *what* is next.
    """
    if intention.state is State.ADOPTED:
        intention.to(State.ACTIVE, "cycle start")
    if intention.state is not State.ACTIVE:
        return None
    if agent.beliefs.holds(intention.subject, intention.goal.satisfied_when, now) is True:
        intention.to(State.ACHIEVED, "satisfied before step")
        return StepResult.completed(achieved=True)

    if intention.step >= len(intention.plan.steps):
        # Every step of this plan has run and the goal is still not satisfied.
        alternative = next_applicable_plan(agent, intention, now)
        if alternative is not None:
            intention.switch_plan(alternative, "previous plan exhausted, next context holds")
            return StepResult.started(plan_switched=alternative.id)
        intention.to(
            State.WAITING_EVENT,
            "plan steps done, waiting for evidence",
        )
        intention.waiting_until = _deadline(intention, now, waiting_seconds)
        return StepResult.waiting(reason="plan_exhausted")

    step = intention.plan.steps[intention.step]
    intention.detail["last_action"] = step.action
    intention.detail["last_params"] = step.params
    return StepResult(StepOutcome.STARTED, {"action": step.action, "params": step.params,
                                            "step_index": intention.step})


def _deadline(intention: Intention, now: datetime, waiting_seconds: int) -> datetime:
    from datetime import timedelta

    return now + timedelta(seconds=waiting_seconds)


def on_step_result(
    agent: BDIAgent,
    intention: Intention,
    result: StepResult,
    now: datetime,
    *,
    waiting_seconds: int = 900,
    max_retries: int = 3,
) -> None:
    """Apply a step outcome to the intention, respecting the state machine."""
    attempts = int(intention.detail.get("attempts", 0))
    match result.outcome:
        case StepOutcome.STARTED:
            intention.detail["attempts"] = attempts + 1
            intention.detail["last_outcome"] = "started"
        case StepOutcome.COMPLETED:
            intention.step += 1
            intention.detail["attempts"] = 0
            intention.detail["last_outcome"] = "completed"
            intention.version += 1
        case StepOutcome.WAITING:
            # Waiting again on the same external event is not a transition: the intention
            # is already waiting. Only the deadline moves, which is what "still waiting"
            # means. Transitioning here would make every second cycle illegal.
            if intention.state is not State.WAITING_EVENT:
                intention.to(State.WAITING_EVENT, "step waits for an external event")
            intention.waiting_until = _deadline(intention, now, waiting_seconds)
            intention.detail["last_outcome"] = "waiting"
        case StepOutcome.RETRY:
            intention.detail["attempts"] = attempts + 1
            intention.detail["last_outcome"] = "retry"
            if attempts + 1 >= max_retries:
                _fail(agent, intention, "retry budget exhausted")
            else:
                intention.waiting_until = None
        case StepOutcome.FAILED:
            _fail(agent, intention, result.detail.get("reason", "step failed"))


def _fail(agent: BDIAgent, intention: Intention, why: str) -> None:
    if intention.state in (State.WAITING_EVENT, State.ACTIVE, State.AWAITING_APPROVAL):
        intention.to(State.FAILED, why)
    elif intention.state is State.ADOPTED:
        intention.to(State.ACTIVE, "fail from adopted")
        intention.to(State.FAILED, why)
    else:  # suspended: cannot fail directly; record it and leave to the owner
        intention.detail["failure_pending"] = why
        return
    agent.capability_gaps.append(
        {
            "goal": intention.goal.id,
            "subject": intention.subject,
            "reason": why,
            "at": "",
            "agent_id": agent.agent_id,
        }
    )


def expire_waiting(agent: BDIAgent, now: datetime) -> list[Intention]:
    """Fail every intention whose waiting deadline passed. Returns what changed."""
    failed: list[Intention] = []
    for i in list(agent.intentions):
        if (i.state is State.WAITING_EVENT and i.waiting_until is not None
                and now >= i.waiting_until):
            i.to(State.FAILED, "waiting deadline passed")
            failed.append(i)
            agent._record_gap(i.goal, i.subject, "waiting deadline passed", now)
    return failed


def resume_waiting(agent: BDIAgent, now: datetime) -> list[Intention]:
    """Give waiting intentions another chance once their evidence changed."""
    resumed: list[Intention] = []
    for i in list(agent.intentions):
        if i.state is not State.WAITING_EVENT:
            continue
        if i.waiting_until is not None and now >= i.waiting_until:
            continue
        if agent.beliefs.holds(i.subject, i.goal.satisfied_when, now) is True:
            i.to(State.ACHIEVED, "evidence arrived while waiting")
            resumed.append(i)
        elif can_switch_plan(agent, i, now) or i.step < len(i.plan.steps):
            i.to(State.ACTIVE, "evidence allows progress")
            resumed.append(i)
    return resumed
