"""The lab: scenarios, comparisons, and the language port.

SPDX-License-Identifier: Apache-2.0

The lab is where a reviewer answers "what if". Two rules make its output admissible in a
meeting:

* **The input is closed.** ``ScenarioRequest`` accepts only the intervention types the
  catalogue allows, with numeric values. There is no way to send code, a model name, or a
  free-text prompt into the simulator.
* **Every figure carries its run.** Each response includes the run id, the replication
  count actually used, the half-widths, and a verdict of ``conclusive`` or
  ``inconclusive`` with the metrics that failed to narrow. The UI is required to show the
  verdict next to the number.
"""

from __future__ import annotations

import asyncio
from typing import Any

from fastapi import APIRouter, HTTPException, Query, Request

from tawam.language.port import (
    ALLOWED_INTERVENTIONS,
    FakeLanguageModel,
    LanguageBudget,
    LanguagePort,
    validate_interventions,
)
from tawam.sim import ScenarioSpec

from .deps import state
from .schemas import AskRequest, CompareRequest, ScenarioRequest

router = APIRouter(tags=["lab"])


def _spec(body: ScenarioRequest) -> ScenarioSpec:
    ok, reason = validate_interventions(body.interventions or [], ALLOWED_INTERVENTIONS)
    if body.interventions and not ok:
        raise HTTPException(422, {"interventions": reason,
                                  "allowed": sorted(ALLOWED_INTERVENTIONS)})
    interventions = body.interventions
    return ScenarioSpec(
        horizon_days=body.horizon_days,
        replications=body.replications,
        seed=body.seed,
        interventions=tuple(interventions),
        stop_when_half_width_pct=body.stop_when_half_width_pct,
        min_replications=body.min_replications,
    )


@router.get("/api/lab/catalogue")
def lab_catalogue(request: Request) -> dict[str, Any]:
    """The knobs, so the UI never offers an intervention the engine will refuse."""
    st = state(request)
    runs = st.store.list_sim_runs(limit=20)
    return {
        "interventions": [
            {
                "type": "machine_down_hours",
                "params": ["target", "value"],
                "label": {"en": "Machine down (hours)", "ar": "توقف آلة (ساعات)",
                          "zh": "停机（小时）"},
                "targets": sorted({m["object_id"] for m in
                                   st.store.list_object_states("machine", limit=500)}),
                "unit": "h",
            },
            {
                "type": "demand_pct",
                "params": ["value"],
                "label": {"en": "Demand change (%)", "ar": "تغيّر الطلب (%)",
                          "zh": "需求变化（%）"},
                "targets": [],
                "unit": "%",
            },
            {
                "type": "supplier_delay_days",
                "params": ["target", "value"],
                "label": {"en": "Supplier delay (days)", "ar": "تأخر مورد (أيام)",
                          "zh": "供应商延迟（天）"},
                "targets": sorted({s["object_id"] for s in
                                   st.store.list_object_states("supplier", limit=500)}),
                "unit": "d",
            },
            {
                "type": "extra_shift",
                "params": ["target", "value"],
                "targets": sorted({m["object_id"] for m in
                                   st.store.list_object_states("work_center", limit=500)}),
                "label": {"en": "Extra shifts per week", "ar": "ورديات إضافية أسبوعيا",
                          "zh": "每周加班班次"},
                "unit": "",
            },
            {
                "type": "reorder_point",
                "params": ["value"],
                "label": {"en": "Reorder point (days of cover)", "ar": "نقطة إعادة الطلب (أيام)",
                          "zh": "再订货点（天）"},
                "targets": [],
                "unit": "d",
            },
            {
                "type": "payment_terms_days",
                "params": ["value"],
                "label": {"en": "Payment terms (days)", "ar": "مدة السداد (أيام)",
                          "zh": "付款期限（天）"},
                "targets": [],
                "unit": "d",
            },
        ],
        "recent_runs": [
            {
                "run_id": run.get("run_id"),
                "created_at": run.get("created_at"),
                "model_version": run.get("model_version"),
                "scenario": run.get("scenario"),
                "replications": run.get("replications"),
                "status": run.get("status"),
            }
            for run in runs
        ],
        "model_version": getattr(st.sim.parameters, "version", "order-to-cash/1.0.0"),
    }


@router.post("/api/lab/run")
async def run_scenario(request: Request, body: ScenarioRequest) -> dict[str, Any]:
    st = state(request)
    spec = _spec(body)
    # the model is CPU-bound; a worker thread keeps the event stream alive meanwhile
    result = await asyncio.to_thread(st.sim.run, spec, persist=body.persist)
    payload = result.as_dict(keep_replications=False)
    payload["credibility"] = _credibility_block(st, list(payload.get("metrics") or {}))
    st.bus.publish("sim", {"run_id": result.run_id, "verdict": result.verdict})
    return payload


@router.post("/api/lab/compare")
async def compare(request: Request, body: CompareRequest) -> dict[str, Any]:
    st = state(request)
    baseline = _spec(body.baseline)
    alternative = _spec(body.alternative)
    if baseline.replications != alternative.replications:
        raise HTTPException(422, "a paired comparison needs the same replication count")
    payload = await asyncio.to_thread(st.sim.compare, baseline, alternative,
                                      persist=body.baseline.persist)
    st.bus.publish("sim", {"compare": True,
                           "baseline": payload.get("baseline", {}).get("run_id")
                           if isinstance(payload.get("baseline"), dict) else None})
    return payload


@router.get("/api/lab/runs")
def runs(request: Request, limit: int = Query(default=20, ge=1, le=100)) -> dict[str, Any]:
    st = state(request)
    return {"runs": st.store.list_sim_runs(limit=limit)}


@router.get("/api/lab/runs/{run_id}")
def run_detail(request: Request, run_id: str) -> dict[str, Any]:
    st = state(request)
    run = st.store.get_sim_run(run_id)
    if run is None:
        raise HTTPException(404, f"unknown run {run_id!r}")
    return run


@router.post("/api/lab/ask")
def ask(request: Request, body: AskRequest) -> dict[str, Any]:
    """Natural language in, grounded sentence out — or a refusal, never a guess.

    The port is given exactly the facts the twin holds for the question's department. Any
    digit the model produces that is not in that fact set invalidates the answer, and the
    deterministic template is used instead. That is the whole defence against a fluent
    wrong number appearing in front of an operator.
    """
    st = state(request)
    department = body.department or "executive"
    if not st.catalogue.has_department(department):
        raise HTTPException(404, f"unknown department {department!r}")
    from tawam.kpi.engine import KpiEngine
    from tawam.projections import BeliefDeriver

    engine = KpiEngine(st.store, st.catalogue, clock=st.now)
    facts: dict[str, Any] = {}
    for kpi in engine.for_department(department):
        if kpi.value is not None:
            facts[f"kpi:{kpi.id}"] = round(float(kpi.value), 4)
    deriver = BeliefDeriver(st.store, st.catalogue, clock=st.now)
    for belief in deriver.derive(st.catalogue.department(department)):
        facts[f"belief:{belief.subject}.{belief.name}"] = belief.value
    runs = st.store.list_sim_runs(limit=1)
    if runs:
        metrics = (runs[0].get("results") or {}).get("metrics") or {}
        for name, summary in metrics.items():
            if isinstance(summary, dict) and summary.get("mean") is not None:
                facts[f"run:{name}"] = round(float(summary["mean"]), 3)

    port = LanguagePort(
        FakeLanguageModel(),
        budget=LanguageBudget.of(200_000),
        clock=st.now,
    )
    # The question is data. The most useful grounded answer the twin can give is a
    # sentence composed from its own facts; the model is allowed to phrase it but never to
    # supply a number. `explain` is the port's grounded-copy path, and the fallback
    # template is used verbatim when the model produces anything ungrounded.
    # F-504: a metric the model was wrong about must not be quoted in an answer. Both `kpi:`
    # and `run:` facts name metrics a credibility verdict can cover, and a sentence that
    # quotes a run figure is exactly as untrustworthy as one that quotes a KPI.
    quoted = sorted({key.split(":", 1)[-1] for key in facts
                     if key.startswith(("kpi:", "run:"))})
    credibility = _credibility_block(st, quoted)
    if not credibility["advice_allowed"]:
        blocked = ", ".join(sorted(credibility["blocked"]))
        return {
            "answer": _refusal(st, body.language, blocked),
            "valid": True,
            "used_template": True,
            "advice_allowed": False,
            "blocked": credibility["blocked"],
            "model_id": "gate",
            "rejected_reasons": [],
            "facts_cited": [],
            "language": body.language,
        }

    template = _template_for(body.question, facts, body.language)
    draft = port.draft(template, facts, agent_id=department, fallback_text=template)
    st.audit.record(actor="language", action="language.answer",
                    object_ref=f"agent:{department}",
                    detail={"question": body.question[:200], "fallback": draft.fallback})
    return {
        "answer": draft.rendered,
        "valid": not draft.fallback,
        "used_template": draft.fallback,
        "model_id": draft.model_id,
        "rejected_reasons": port.rejections[-5:],
        "facts_cited": sorted(facts.keys())[:60],
        "language": body.language,
        # Present on every answer, not only on refusals: a client that has to infer "this one
        # was gated" from the absence of a key will eventually get it wrong.
        "advice_allowed": credibility["advice_allowed"],
        "credibility": credibility,
    }


def _refusal(st: Any, language: str, blocked: str) -> str:
    """Say that the model is not to be quoted. Never a number, never a hedge.

    The metric names are filled here rather than through the placeholder mechanism: they are
    identifiers from the twin's own catalogue, not figures, and rendering them through
    ``LanguagePort.render`` would make them look like one.
    """
    from tawam.language.phrases import compose

    # The slot is filled through compose(), not afterwards: compose() strips an unfilled slot,
    # so a post-hoc replace would find nothing left to replace.
    return compose("refused", language, [blocked])


def _credibility_block(st: Any, metrics: list[str]) -> dict[str, Any]:
    """The gate every advisory figure passes through (SPEC.md F-504).

    A disabled metric withdraws the leading number rather than annotating it: a screen that
    says "throughput 12.4/day (this model was wrong on this metric)" invites the reader to
    use 12.4 anyway. The figure is returned as ``None`` with the reason, so the UI has nothing
    to show but the explanation.
    """
    from tawam.sim.credibility import StoredCredibility

    record = StoredCredibility(st.store, clock=st.now)
    blockers = record.blocked(metrics)
    allowed, _ = record.advice_allowed(metrics)
    return {
        "advice_allowed": allowed,
        "blocked": blockers,
        "labels": {name: record.advisory_label(record.verdict(name)) for name in metrics},
        "journal": {name: record.record(name).as_dict()["journal"] for name in metrics
                    if record.record(name).journal},
    }


def _template_for(question: str, facts: dict[str, Any], language: str) -> str:
    """Choose a grounded sentence shape, in the language the caller asked for.

    Selection is by keyword over the question -- deliberately boring and inspectable rather
    than another model call deciding what the answer should be about. The sentences
    themselves live in ``tawam.language.phrases`` with English, Arabic and Chinese versions;
    this function only chooses the shape and the two facts that fill it.
    """
    from tawam.language.phrases import compose, shape_for

    shape = shape_for(question)
    kpi_keys = sorted(key for key in facts if key.startswith("kpi:"))
    run_keys = sorted(key for key in facts if key.startswith("run:"))
    belief_keys = sorted(key for key in facts if key.startswith("belief:"))

    def pick(keys: list[str], fallbacks: list[str], taken: set[str]) -> str | None:
        """The first key not already used in this sentence, so the two slots differ."""
        for pool in (keys, fallbacks):
            for key in pool:
                if key not in taken:
                    taken.add(key)
                    return key
        return None

    taken: set[str] = set()
    pools: list[tuple[list[str], list[str]]] = []
    if shape == "late":
        runs = run_keys or kpi_keys
        pools = [([k for k in runs if "on_time" in k or "late" in k], runs),
                 ([k for k in runs if "cycle" in k], runs)]
    elif shape == "cost":
        pools = [([k for k in kpi_keys if any(w in k for w in ("runway", "dso", "cost"))],
                  kpi_keys), ([], kpi_keys)]
    elif shape == "stock":
        pools = [([k for k in kpi_keys if "inventory" in k], kpi_keys),
                 ([k for k in kpi_keys if "stockout" in k], kpi_keys)]
    elif shape == "machine":
        pools = [([k for k in kpi_keys if "availability" in k or "mtbf" in k], kpi_keys),
                 ([k for k in belief_keys if "vibration" in k], belief_keys or kpi_keys)]
    elif shape == "supplier":
        pools = [([k for k in kpi_keys if "supplier" in k], kpi_keys)]
    else:
        pools = [(kpi_keys, kpi_keys)]

    chosen = [f"{{fact:{key}}}" for key in
              (pick(pool, back, taken) for pool, back in pools) if key]
    if not chosen:
        # Nothing grounded to say: say that, in the caller's language.
        return compose("none", language, [])
    return compose(shape, language, chosen)
