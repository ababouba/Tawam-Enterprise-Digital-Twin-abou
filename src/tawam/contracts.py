"""Normative contracts shared by every layer of Tawam.

SPDX-License-Identifier: Apache-2.0

These models are the vocabulary of the twin: an ``Event`` is how the world speaks,
``Proposal`` is how an agent asks, ``Decision`` is how policy answers. Behaviour that
reads them is elsewhere; here nothing happens, so that every layer can depend on this
module without dragging a dependency behind it.

Split from ``core_reference.py`` section 1 (SPEC.md F-001); behaviour and field names
are unchanged, additions are additive only.
"""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass
from datetime import UTC, datetime
from enum import StrEnum
from typing import Any, Literal

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, field_validator

Scalar = bool | int | float | str

#: ``object_type:object_id`` — the address of one thing in the twin, e.g. ``machine:M-03``.
Subject = str

EVENT_TYPE_PATTERN = r"^[a-z_]+\.[a-z_]+(?:\.[a-z_]+)+$"
SUBJECT_PATTERN = r"^[a-z_]+:[A-Za-z0-9_.:\-]+$"


def canonical_json(value: Any) -> str:
    """Byte-stable JSON: sorted keys, no whitespace, UTF-8 kept readable.

    Used for payload hashes, audit hashes and byte-identical replay comparison. Any
    change that alters this function invalidates stored hashes; treat it as normative.
    """
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False)


def sha256_of(value: Any) -> str:
    """``sha256:`` + hex of the canonical JSON form of ``value``."""
    return "sha256:" + hashlib.sha256(canonical_json(value).encode("utf-8")).hexdigest()


def utc_now() -> datetime:
    return datetime.now(UTC)


def parse_subject(subject: str) -> tuple[str, str]:
    """``'machine:M-03'`` -> ``('machine', 'M-03')``. Raises on a malformed subject."""
    if subject.count(":") < 1:
        raise ValueError(f"subject must look like 'type:id', got {subject!r}")
    object_type, object_id = subject.split(":", 1)
    if not object_type or not object_id:
        raise ValueError(f"subject must look like 'type:id', got {subject!r}")
    return object_type, object_id


class Frozen(BaseModel):
    """Immutable record. Rejects unknown fields so a typo cannot silently vanish."""

    model_config = ConfigDict(frozen=True, extra="forbid")


class ObjectRef(Frozen):
    type: str
    id: str
    role: str = ""

    def subject(self) -> Subject:
        return f"{self.type}:{self.id}"


class Label(Frozen):
    """A display string in every language the product ships."""

    en: str
    ar: str
    zh: str


class Event(Frozen):
    """An immutable fact.

    Object-centric: one fact, many objects it touches. Unique on ``(source, event_id)``.
    ``occurred_at`` orders the business; ``recorded_at`` answers "what did we know at T"
    and is the only field a backtest may filter on to avoid leakage.
    """

    event_id: str = Field(min_length=1, max_length=200)
    source: str = Field(min_length=1, max_length=100)
    type: str = Field(pattern=EVENT_TYPE_PATTERN)
    occurred_at: AwareDatetime
    recorded_at: AwareDatetime
    lifecycle: Literal["instant", "start", "complete", "suspend", "resume"] = "instant"
    objects: tuple[ObjectRef, ...] = Field(min_length=1)
    actor_ref: str | None = None  # pseudonym, never a name
    data: dict[str, Any] = Field(default_factory=dict)
    schema_version: int = Field(default=1, ge=1)

    @field_validator("objects")
    @classmethod
    def _unique_objects(cls, value: tuple[ObjectRef, ...]) -> tuple[ObjectRef, ...]:
        seen = {(o.type, o.id, o.role) for o in value}
        if len(seen) != len(value):
            raise ValueError("duplicate object reference in event")
        return value

    def payload_hash(self) -> str:
        """Hash of everything except when the twin learned it.

        ``recorded_at`` is excluded on purpose: a replay that re-records an event at a
        different wall-clock time must produce the same hash, while any change to the
        business content must change it.
        """
        body = self.model_dump(mode="json", exclude={"recorded_at"})
        return sha256_of(body)

    def subjects(self) -> tuple[Subject, ...]:
        return tuple(o.subject() for o in self.objects)

    def primary_subject(self) -> Subject:
        return self.objects[0].subject()


class Belief(Frozen):
    """What an agent holds true now about one subject.

    Expires: after ``ttl_seconds`` the belief is UNKNOWN, never False. Revision keeps the
    newest observation; a claim received from another agent never overwrites a projected
    fact because its ``source`` is the sender and the projection wins on ``as_of`` order.
    """

    subject: str = Field(pattern=SUBJECT_PATTERN)
    name: str = Field(pattern=r"^[a-z_][a-z0-9_]*$")
    value: Scalar
    as_of: AwareDatetime
    ttl_seconds: int = Field(gt=0)
    source: str = Field(min_length=1)
    confidence: float = Field(default=1.0, ge=0.0, le=1.0)

    def is_fresh(self, now: datetime) -> bool:
        from datetime import timedelta

        return self.as_of + timedelta(seconds=self.ttl_seconds) >= now


Condition = tuple[str, Literal["==", "!=", ">", ">=", "<", "<="], Scalar]


class Step(Frozen):
    action: str
    params: dict[str, Any] = Field(default_factory=dict)

    @field_validator("action")
    @classmethod
    def _dotted(cls, value: str) -> str:
        if value.count(".") < 1:
            raise ValueError("action must be '<domain>.<verb>'")
        return value


class Plan(Frozen):
    id: str
    goal: str
    context: tuple[Condition, ...] = ()
    steps: tuple[Step, ...] = Field(min_length=1)
    preference: int = 0

    @field_validator("context", mode="before")
    @classmethod
    def _ctx(cls, value: Any) -> Any:
        return tuple(tuple(c) for c in (value or ()))

    @field_validator("steps", mode="before")
    @classmethod
    def _steps(cls, value: Any) -> Any:
        return tuple(value)


class Goal(Frozen):
    id: str
    name: Label
    scope: str
    kind: Literal["maintain", "achieve"]
    priority: int = Field(ge=0, le=100)
    when: tuple[Condition, ...]
    satisfied_when: tuple[Condition, ...]

    @field_validator("when", "satisfied_when", mode="before")
    @classmethod
    def _conds(cls, value: Any) -> Any:
        out = tuple(tuple(c) for c in value)
        if not out:
            raise ValueError("a goal needs at least one condition")
        return out


class Proposal(Frozen):
    """What an agent asks permission to do. The agent never does it itself.

    ``id`` doubles as the idempotency key of the eventual external effect, and
    ``proposal_hash`` covers every field an approver must see, so an approval of one
    proposal can never authorise a different one.
    """

    id: str = Field(min_length=1, max_length=100)
    agent_id: str = Field(min_length=1)
    subject: str = Field(pattern=SUBJECT_PATTERN)
    action: str
    params: dict[str, Any] = Field(default_factory=dict)
    amount: float = Field(default=0.0, ge=0.0)
    reason: dict[str, Any]
    preconditions: tuple[Condition, ...] = ()
    created_at: AwareDatetime | None = None

    @field_validator("preconditions", mode="before")
    @classmethod
    def _pre(cls, value: Any) -> Any:
        return tuple(tuple(c) for c in (value or ()))

    def proposal_hash(self) -> str:
        body = self.model_dump(mode="json", exclude={"created_at"})
        return sha256_of(body)


class DecisionOutcome(StrEnum):
    FORBIDDEN = "forbidden"
    OBSERVE = "observe"
    RECOMMEND = "recommend"
    DRAFT = "draft"
    APPROVAL = "approval"
    EXECUTE = "execute"


@dataclass(frozen=True)
class Decision:
    """The verdict of policy on one proposal. Deterministic, code-owned."""

    outcome: str
    approver_role: str | None = None
    effective_level: str = "A0"
    reason: str = ""


class AgentLevel(StrEnum):
    A0 = "A0"
    A1 = "A1"
    A2 = "A2"
    A3 = "A3"
    A4 = "A4"


LEVELS: tuple[str, ...] = ("A0", "A1", "A2", "A3", "A4")


def min_level(*levels: str) -> str:
    """The weakest of several autonomy levels: ``effective = min(...)``."""
    return min(levels, key=LEVELS.index)


class Lifecycle(StrEnum):
    REGISTERED = "registered"
    SHADOW = "shadow"
    PROBATION = "probation"
    CERTIFIED = "certified"
    SUSPENDED = "suspended"
    RETIRED = "retired"


LIFECYCLE_TRANSITIONS: dict[Lifecycle, set[Lifecycle]] = {
    Lifecycle.REGISTERED: {Lifecycle.SHADOW, Lifecycle.RETIRED},
    Lifecycle.SHADOW: {Lifecycle.PROBATION, Lifecycle.SUSPENDED, Lifecycle.RETIRED},
    Lifecycle.PROBATION: {Lifecycle.CERTIFIED, Lifecycle.SHADOW, Lifecycle.SUSPENDED,
                          Lifecycle.RETIRED},
    Lifecycle.CERTIFIED: {Lifecycle.SUSPENDED, Lifecycle.RETIRED},
    Lifecycle.SUSPENDED: {Lifecycle.SHADOW, Lifecycle.RETIRED},
    Lifecycle.RETIRED: set(),
}


def lifecycle_allows(current: Lifecycle, target: Lifecycle) -> bool:
    return target in LIFECYCLE_TRANSITIONS[current]


class Performative(StrEnum):
    INFORM = "inform"
    REQUEST = "request"
    ACCEPT = "accept"
    REFUSE = "refuse"


class AgentMessage(Frozen):
    """The only channel between agents besides events. No free-form chat."""

    id: str
    sender: str
    recipient: str
    performative: Performative
    subject: str
    content: dict[str, Any] = Field(default_factory=dict)
    ref: str | None = None
    expires_at: AwareDatetime
    created_at: AwareDatetime


class Claim(Frozen):
    """A reservation of a scarce thing (machine-hours, a dock, a budget) for a window."""

    intention_id: str
    resource: str
    starts_at: AwareDatetime
    ends_at: AwareDatetime
    amount: float = Field(default=1.0, gt=0.0)

    @field_validator("ends_at")
    @classmethod
    def _window_is_not_empty(cls, ends_at: AwareDatetime, info: Any) -> AwareDatetime:
        starts_at = info.data.get("starts_at")
        if starts_at is not None and ends_at <= starts_at:
            raise ValueError("a claim must end after it starts")
        return ends_at

    def overlaps(self, other: Claim) -> bool:
        return self.resource == other.resource and self.starts_at < other.ends_at \
            and other.starts_at < self.ends_at


class Problem(BaseModel):
    """RFC 9457 problem details. Every API error is one of these."""

    type: str = "about:blank"
    title: str
    status: int
    detail: str = ""
    instance: str | None = None
