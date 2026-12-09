"""Request and response models. Validation happens here, once, before any handler runs.

SPDX-License-Identifier: Apache-2.0
"""

from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field

from tawam.language.port import ALLOWED_INTERVENTIONS


class ApiModel(BaseModel):
    model_config = ConfigDict(extra="forbid")


class DecisionRequest(ApiModel):
    approve: bool
    #: The hash the reviewer was shown. The server re-derives it from the stored proposal
    #: and refuses a mismatch: what was approved is what executes.
    proposal_hash: str = Field(min_length=8, max_length=80)
    note: str = Field(default="", max_length=500)
    #: Optional override, used only by the twin office for an escalation it owns.
    role: str | None = None


class IngestText(ApiModel):
    """A raw event as a partner would post it: no trust, full validation downstream."""

    model_config = ConfigDict(extra="allow")


class IngestRequest(ApiModel):
    events: list[dict[str, Any]] = Field(min_length=1, max_length=5000)
    source: str = Field(default="api", max_length=64)


class ScenarioRequest(ApiModel):
    horizon_days: float = Field(default=14, gt=0, le=90)
    replications: int = Field(default=30, ge=2, le=400)
    seed: int = Field(default=42)
    interventions: list[dict[str, Any]] = Field(default_factory=list, max_length=8)
    stop_when_half_width_pct: float | None = Field(default=5.0, ge=0.5, le=50)
    min_replications: int = Field(default=8, ge=2, le=100)
    persist: bool = True


class CompareRequest(ApiModel):
    baseline: ScenarioRequest
    alternative: ScenarioRequest


class Intervention(ApiModel):
    type: Literal[tuple(ALLOWED_INTERVENTIONS)]  # type: ignore[valid-type]
    value: float
    target: str | None = None


class CycleRequest(ApiModel):
    department: str
    subjects: list[str] | None = Field(default=None, max_length=50)
    #: Advance the twin's clock by this many hours before running, to replay a day.
    advance_hours: float = Field(default=0, ge=0, le=24 * 30)


class ApprovalPolicy(ApiModel):
    """Tenant ceiling and escalation thresholds — governance, not preference."""

    max_level: Literal["A0", "A1", "A2", "A3", "A4"] = "A3"
    amount_limit: float = Field(default=5000, ge=0)
    reason: str = Field(default="", max_length=300)


class PromoteRequest(ApiModel):
    evaluation_passed: bool = False
    shadow_days: int = Field(default=0, ge=0)
    proposals_decided: int = Field(default=0, ge=0)
    acceptance_rate: float = Field(default=0.0, ge=0, le=1)
    false_alarms_per_week: float = Field(default=99.0, ge=0)
    owner_user: str = ""
    signature: str = ""
    reviewed_by: str | None = None


class SuspendRequest(ApiModel):
    reason: str = Field(min_length=3, max_length=300)


class KillSwitchRequest(ApiModel):
    engaged: bool
    reason: str = Field(default="drill", max_length=300)


class AskRequest(ApiModel):
    """A question in natural language about the current twin state.

    Handled by the language port: the answer is composed from facts the twin holds, and
    every number must be one the twin supplied.
    """

    question: str = Field(min_length=1, max_length=500)
    department: str | None = None
    language: Literal["en", "ar", "zh"] = "en"
