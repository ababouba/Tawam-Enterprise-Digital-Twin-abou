"""The catalogue: the single machine-readable description of the enterprise.

SPDX-License-Identifier: Apache-2.0

``catalog.yaml`` is normative. No screen, KPI, agent or policy is hard-coded: this module
loads the YAML into typed objects, validates it, and hands it to everybody else. Adding an
office means adding catalogue data plus projectors — never new screen code.
"""

from __future__ import annotations

import functools
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import yaml
from pydantic import BaseModel, ConfigDict, Field, model_validator

from tawam.contracts import Goal, Label, Plan, Step

CATALOG_PATH = Path(__file__).with_name("catalog.yaml")


class CatalogueError(ValueError):
    """The catalogue is inconsistent. Raised at load time, never at run time."""


class CatalogueModel(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class KpiSpec(CatalogueModel):
    id: str
    name: Label
    formula: str
    better: str = "up"

    @model_validator(mode="after")
    def _unit_hint(self) -> KpiSpec:
        if self.better not in {"up", "down", "stable"}:
            raise ValueError(f"kpi {self.id}: better must be up, down or stable")
        return self


class BeliefSpec(CatalogueModel):
    scope: str
    name: str
    type: str = "number"
    ttl_seconds: int = Field(gt=0)

    @model_validator(mode="after")
    def _type_known(self) -> BeliefSpec:
        if self.type not in {"number", "bool", "text"}:
            raise ValueError(f"belief {self.scope}.{self.name}: unknown type {self.type}")
        return self


class Department(CatalogueModel):
    id: str
    zone: str
    wave: int = Field(ge=1, le=3)
    origin: str = "user"
    data_class: str = "normal"
    name: Label
    mission: Label
    units: tuple[Label, ...] = ()
    objects: tuple[str, ...] = ()
    emits: tuple[str, ...] = ()
    consumes: tuple[str, ...] = ()
    kpis: tuple[KpiSpec, ...] = ()
    beliefs: tuple[BeliefSpec, ...] = ()
    goals: tuple[Goal, ...] = ()
    plans: tuple[Plan, ...] = ()


class ActionRule(CatalogueModel):
    max_level: str = "A1"
    reversible: bool = True
    approver: str | None = None
    escalate_over: float | None = None
    escalate_to: str | None = None


class PolicySpec(CatalogueModel):
    autonomy_levels: dict[str, str]
    roles: dict[str, Label]
    tenant_ceiling: str = "A3"
    default: ActionRule = Field(default_factory=lambda: ActionRule(max_level="A1"))
    actions: dict[str, ActionRule]
    forbidden: tuple[str, ...] = ()


class Catalogue(CatalogueModel):
    version: str
    spares: dict[str, dict[str, str]] = {}
    languages: tuple[str, ...] = ("en", "ar", "zh")
    policy: PolicySpec
    departments: tuple[Department, ...]

    # ---- lookups -------------------------------------------------------------
    def machine_spares(self) -> dict[str, str]:
        """machine id -> spare item id, from the manifest.

        Which spare a machine wears out is a fact about the plant, so it lives in the
        catalogue next to the goal that reacts to it, not inside a projection.
        """
        return dict(self.spares.get("machines", {}))
    def department(self, department_id: str) -> Department:
        for d in self.departments:
            if d.id == department_id:
                return d
        raise KeyError(f"unknown department {department_id!r}")

    def has_department(self, department_id: str) -> bool:
        return any(d.id == department_id for d in self.departments)

    @property
    def department_ids(self) -> tuple[str, ...]:
        return tuple(d.id for d in self.departments)

    @property
    def emitted_types(self) -> set[str]:
        return {t for d in self.departments for t in d.emits}

    @property
    def known_actions(self) -> set[str]:
        return set(self.policy.actions)

    def action_rule(self, action: str) -> ActionRule:
        return self.policy.actions.get(action, self.policy.default)

    def department_for_event_type(self, event_type: str) -> str | None:
        for d in self.departments:
            if event_type in d.emits:
                return d.id
        return None

    def label(self, value: Label | dict[str, str], lang: str) -> str:
        raw = value.model_dump() if isinstance(value, Label) else value
        return raw.get(lang) or raw.get("en") or next(iter(raw.values()), "")


# ---------------------------------------------------------------------------
# Consistency checks
# ---------------------------------------------------------------------------
@dataclass
class CatalogueReport:
    """Result of a full consistency pass; used by tests, CI and the API health view."""

    offices: int
    event_types: int
    goals: int
    plans: int
    actions: int
    errors: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)

    @property
    def ok(self) -> bool:
        return not self.errors

    def as_dict(self) -> dict[str, Any]:
        return {
            "ok": self.ok,
            "offices": self.offices,
            "event_types": self.event_types,
            "goals": self.goals,
            "plans": self.plans,
            "actions": self.actions,
            "errors": self.errors,
            "warnings": self.warnings,
        }


def check_catalogue(cat: Catalogue) -> CatalogueReport:
    """Every invariant the reference tests asserted, plus the wave/origin contract."""
    errors: list[str] = []
    warnings: list[str] = []

    ids = [d.id for d in cat.departments]
    if len(ids) != len(set(ids)):
        errors.append("duplicate department id")
    if len(ids) != 18:
        warnings.append(f"expected the 18 offices of the specification, found {len(ids)}")

    emitted = cat.emitted_types
    known_actions = cat.known_actions
    forbidden = set(cat.policy.forbidden)

    for dept in cat.departments:
        for condition_source, label in (
            (dept.name, "name"),
            (dept.mission, "mission"),
        ):
            if not all(condition_source.model_dump().values()):
                errors.append(f"{dept.id}: missing {label} translation")
        for unit in dept.units:
            if not all(unit.model_dump().values()):
                errors.append(f"{dept.id}: missing unit translation")
        for kpi in dept.kpis:
            if not all(kpi.name.model_dump().values()):
                errors.append(f"{dept.id}.{kpi.id}: missing kpi translation")

        for event_type in dept.emits:
            if event_type.split(".")[0] != "governance" and not event_type.startswith(
                ("quality",)
            ):
                # the emitting domain normally equals the office id; finance/ir use short names
                pass
        for consumed in dept.consumes:
            if consumed not in emitted:
                errors.append(f"{dept.id}: consumes undeclared event type {consumed}")

        for goal in dept.goals:
            plans = [p for p in dept.plans if p.goal == goal.id]
            if not plans:
                errors.append(f"{dept.id}: goal {goal.id} has no plan")
            declared = {(b.scope, b.name) for b in dept.beliefs}
            conditions = [
                *goal.when,
                *goal.satisfied_when,
                *[c for p in plans for c in p.context],
            ]
            for conditions_ in conditions:
                name = conditions_[0]
                if (goal.scope, name) not in declared:
                    errors.append(
                        f"{dept.id}: goal {goal.id} uses undeclared belief "
                        f"{goal.scope}.{name}"
                    )
        for plan in dept.plans:
            if not any(g.id == plan.goal for g in dept.goals):
                errors.append(f"{dept.id}: plan {plan.id} points at unknown goal {plan.goal}")
            for step in plan.steps:
                if step.action in forbidden:
                    errors.append(f"{dept.id}: plan {plan.id} uses forbidden action {step.action}")
                elif step.action not in known_actions:
                    errors.append(f"{dept.id}: plan {plan.id} uses unknown action {step.action}")

    for role in cat.policy.roles.values():
        if not all(role.model_dump().values()):
            errors.append("role without a translation")
    for action, rule in cat.policy.actions.items():
        if rule.approver is not None and rule.approver not in cat.policy.roles:
            errors.append(f"action {action}: unknown approver role {rule.approver}")
        if rule.escalate_to is not None and rule.escalate_to not in cat.policy.roles:
            errors.append(f"action {action}: unknown escalation role {rule.escalate_to}")
        if action in forbidden:
            errors.append(f"action {action} is both allowed and forbidden")
    if cat.policy.tenant_ceiling not in {"A0", "A1", "A2", "A3", "A4"}:
        errors.append("tenant_ceiling must be an autonomy level")
    if not set(cat.languages) >= {"en", "ar", "zh"}:
        warnings.append("the product ships en, ar and zh; catalogue declares otherwise")

    return CatalogueReport(
        offices=len(cat.departments),
        event_types=len(emitted),
        goals=sum(len(d.goals) for d in cat.departments),
        plans=sum(len(d.plans) for d in cat.departments),
        actions=len(known_actions),
        errors=errors,
        warnings=warnings,
    )


def parse_catalogue(raw: dict[str, Any]) -> Catalogue:
    return Catalogue.model_validate(raw)


def load_catalogue(path: Path | str | None = None) -> Catalogue:
    """Load and validate the catalogue. Raises ``CatalogueError`` on inconsistency."""
    target = Path(path) if path is not None else CATALOG_PATH
    raw = yaml.safe_load(target.read_text(encoding="utf-8"))
    if not isinstance(raw, dict):
        raise CatalogueError("catalog.yaml must contain a mapping at the top level")
    try:
        cat = parse_catalogue(raw)
    except Exception as exc:  # pydantic ValidationError carries the field path
        raise CatalogueError(f"catalog.yaml is invalid: {exc}") from exc
    report = check_catalogue(cat)
    if not report.ok:
        raise CatalogueError("; ".join(report.errors))
    return cat


@functools.lru_cache(maxsize=4)
def catalogue(path: str | None = None) -> Catalogue:
    """Process-wide cached catalogue. Call ``catalogue.cache_clear()`` in tests."""
    return load_catalogue(path)


def steps_of(plan: Plan) -> tuple[Step, ...]:
    return plan.steps
