"""A small, deterministic belief-desire-intention engine.

SPDX-License-Identifier: Apache-2.0

Rules of the house:

* No language model, no I/O, no wall clock and no randomness in this package. Time is a
  parameter. Everything is a pure function of (beliefs, goals, plans, now).
* A belief expires: past its TTL it is UNKNOWN, never False. Three-valued logic.
* Commitment is judged by evidence: an intention succeeds when ``satisfied_when`` holds in
  fresh beliefs, not when its steps ran.
* One live intention per (goal, subject). The state machine is the ``TRANSITIONS`` table.

The engine is split into ``engine`` (beliefs, intentions, deliberation) and ``plans``
(step cursor, waiting states, plan switching) so that the commitment rules can be read
on their own.
"""

from tawam.bdi.engine import (
    TERMINAL,
    TRANSITIONS,
    BDIAgent,
    BeliefBase,
    Intention,
    State,
    holds,
    revise_many,
)
from tawam.bdi.plans import (
    StepOutcome,
    advance,
    can_switch_plan,
    next_applicable_plan,
)

__all__ = [
    "TERMINAL",
    "TRANSITIONS",
    "BDIAgent",
    "BeliefBase",
    "Intention",
    "State",
    "StepOutcome",
    "advance",
    "can_switch_plan",
    "holds",
    "next_applicable_plan",
    "revise_many",
]
