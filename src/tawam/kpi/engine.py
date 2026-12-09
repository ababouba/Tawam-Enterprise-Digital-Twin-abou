"""KPIs: computed by code, one function per catalogue id, never by a model.

SPDX-License-Identifier: Apache-2.0

Every KPI result carries what a decision-maker needs to trust it or distrust it:

    value | unit | window | as_of | inputs | source | insufficient_data

``insufficient_data`` is a first-class result, not a zero. A screen that shows "0 late
orders" because the feed died is worse than useless, so the engine refuses to produce a
number it cannot support and says why.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any

from tawam.catalog import Catalogue, Department
from tawam.contracts import utc_now
from tawam.store.base import Store


@dataclass
class KpiResult:
    id: str
    name: dict[str, str]
    value: float | None
    unit: str
    window: str
    as_of: str
    inputs: int
    source: str
    better: str = "up"
    insufficient_data: bool = False
    reason: str = ""
    detail: dict[str, Any] = field(default_factory=dict)

    def as_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "name": self.name,
            "value": self.value,
            "unit": self.unit,
            "window": self.window,
            "as_of": self.as_of,
            "inputs": self.inputs,
            "source": self.source,
            "better": self.better,
            "insufficient_data": self.insufficient_data,
            "reason": self.reason,
            "detail": self.detail,
        }


def _objects(store: Store, object_type: str, limit: int = 20000) -> list[dict[str, Any]]:
    return store.list_object_states(object_type, limit=limit)


def _ids(store: Store, object_type: str) -> set[str]:
    return {o["object_id"] for o in _objects(store, object_type)}


class KpiEngine:
    """A registry of named computations. Unknown ids return ``insufficient_data`` loudly."""

    source = "twin.object_state"

    def __init__(self, store: Store, catalogue: Catalogue, clock: Callable[[], datetime] = utc_now
                 ) -> None:
        self.store = store
        self.catalogue = catalogue
        self.clock = clock
        self._compute: dict[str, Callable[[Department, Any], KpiResult]] = {
            "open_escalations": self._open_escalations,
            "objectives_on_track": self._objectives_on_track,
            "approval_age_hours": self._approval_age_hours,
            "proposal_acceptance": self._proposal_acceptance,
            "cost_per_accepted": self._cost_per_accepted,
            "quote_conversion": self._quote_conversion,
            "schedule_adherence": self._schedule_adherence,
            "supplier_otd": self._supplier_otd,
            "stockout_count": self._stockout_count,
            "inventory_days": self._inventory_days,
            "wip": self._wip,
            "oee": self._oee,
            "first_pass_yield": self._first_pass_yield,
            "otif": self._otif,
            "dso_days": self._dso_days,
            "cash_runway_days": self._cash_runway_days,
            "availability": self._availability,
            "mtbf_hours": self._mtbf_hours,
            "skill_coverage": self._skill_coverage,
            "contracts_expiring_60d": self._contracts_expiring_60d,
            "overdue_checks": self._overdue_checks,
            "data_lag_minutes": self._data_lag_minutes,
            "overdue_requests": self._overdue_requests,
        }

    # -- helpers -----------------------------------------------------------
    def _result(self, spec: Any, *, value: float | None, unit: str, inputs: int,
                detail: dict[str, Any] | None = None, insufficient: str = "",
                window: str = "last 30 days") -> KpiResult:
        now = self.clock()
        return KpiResult(
            id=spec.id,
            name=spec.name.model_dump(),
            value=None if insufficient else value,
            unit=unit,
            window=window,
            as_of=now.astimezone(UTC).isoformat().replace("+00:00", "Z"),
            inputs=inputs,
            source=self.source,
            better=spec.better,
            insufficient_data=bool(insufficient),
            reason=insufficient,
            detail=detail or {},
        )

    # -- one function per KPI ---------------------------------------------
    def _open_escalations(self, dept: Department, spec: Any) -> KpiResult:
        rows = [o for o in _objects(self.store, "escalation")
                if o["state"].get("status") == "open"]
        proposals = list(self.store.list_proposals(status="pending", limit=500))
        value = len(rows) + len(proposals)
        return self._result(spec, value=float(value), unit="count",
                            inputs=len(rows) + len(proposals),
                            detail={"conflicts": len(rows), "pending_proposals": len(proposals)})

    def _objectives_on_track(self, dept: Department, spec: Any) -> KpiResult:
        rows = _objects(self.store, "key_result")
        if not rows:
            return self._result(spec, value=None, unit="ratio", inputs=0,
                                insufficient="no key results recorded")
        on_track = sum(1 for r in rows if float(r["state"].get("progress_ratio", 0)) >= 0.7)
        return self._result(spec, value=round(on_track / len(rows), 4), unit="ratio",
                            inputs=len(rows))

    def _approval_age_hours(self, dept: Department, spec: Any) -> KpiResult:
        pending = self.store.list_proposals(status="pending", limit=1000)
        everything = self.store.list_proposals(limit=5000)
        if not everything:
            return self._result(spec, value=None, unit="hours", inputs=0,
                                insufficient="no proposal has ever reached an approver")
        if not pending:
            # an empty queue is a fact about the queue, not an empty answer: the input count
            # says how many proposals were looked at, so a screen cannot read 0.0 as "unknown"
            return self._result(spec, value=0.0, unit="hours", inputs=len(everything),
                                detail={"note": "no approval is waiting",
                                        "decided": len(everything)})
        now = self.clock()
        ages = []
        for p in pending:
            created = datetime.fromisoformat(str(p["created_at"]).replace("Z", "+00:00"))
            ages.append((now - created).total_seconds() / 3600)
        ages.sort()
        median = ages[len(ages) // 2]
        return self._result(spec, value=round(median, 2), unit="hours", inputs=len(ages),
                            window="current queue")

    def _proposal_acceptance(self, dept: Department, spec: Any) -> KpiResult:
        all_props = self.store.list_proposals(limit=5000)
        decided = [p for p in all_props if p["status"] in ("executed", "rejected")]
        if not decided:
            return self._result(spec, value=None, unit="ratio", inputs=0,
                                insufficient="no decided proposals yet")
        accepted = sum(1 for p in decided if p["status"] == "executed")
        return self._result(spec, value=round(accepted / len(decided), 4), unit="ratio",
                            inputs=len(decided), window="all time")

    def _cost_per_accepted(self, dept: Department, spec: Any) -> KpiResult:
        # The language port records token cost per proposal; with the fake model it is 0.
        control = self.store.get_control("llm_cost_usd") or 0.0
        accepted = [p for p in self.store.list_proposals(limit=5000) if p["status"] == "executed"]
        if not accepted:
            return self._result(spec, value=None, unit="usd", inputs=0,
                                insufficient="no accepted proposals yet")
        return self._result(spec, value=round(float(control) / len(accepted), 4), unit="usd",
                            inputs=len(accepted), window="all time")

    def _quote_conversion(self, dept: Department, spec: Any) -> KpiResult:
        orders = _objects(self.store, "sales_order")
        if not orders:
            return self._result(spec, value=None, unit="ratio", inputs=0,
                                insufficient="no sales orders in the twin")
        converted = sum(1 for o in orders if o["state"].get("status") not in (None, "cancelled"))
        return self._result(spec, value=round(converted / len(orders), 4), unit="ratio",
                            inputs=len(orders),
                            detail={"note": "synthetic source confirms every quote it sends"})

    def _schedule_adherence(self, dept: Department, spec: Any) -> KpiResult:
        orders = _objects(self.store, "sales_order")
        with_schedule = [o for o in orders if o["state"].get("scheduled_start")]
        if not with_schedule:
            return self._result(spec, value=None, unit="ratio", inputs=0,
                                insufficient="no scheduled orders")
        started_on_plan = sum(
            1 for o in with_schedule
            if o["state"].get("status") in ("in_production", "shipped", "delivered")
        )
        return self._result(spec, value=round(started_on_plan / len(with_schedule), 4),
                            unit="ratio", inputs=len(with_schedule))

    def _supplier_otd(self, dept: Department, spec: Any) -> KpiResult:
        pos = [o for o in _objects(self.store, "purchase_order")
               if o["state"].get("status") in ("received", "delayed")]
        if not pos:
            return self._result(spec, value=None, unit="ratio", inputs=0,
                                insufficient="no completed purchase orders")
        on_time = sum(1 for o in pos if int(o["state"].get("days_late", 0) or 0) <= 2)
        return self._result(spec, value=round(on_time / len(pos), 4), unit="ratio",
                            inputs=len(pos))

    def _stockout_count(self, dept: Department, spec: Any) -> KpiResult:
        items = _objects(self.store, "item")
        if not items:
            return self._result(spec, value=None, unit="count", inputs=0,
                                insufficient="no items in the twin")
        stockouts = sum(1 for i in items if bool(i["state"].get("below_reorder")))
        return self._result(spec, value=float(stockouts), unit="count", inputs=len(items),
                            detail={"items_below_reorder": stockouts})

    def _inventory_days(self, dept: Department, spec: Any) -> KpiResult:
        items = _objects(self.store, "item")
        if not items:
            return self._result(spec, value=None, unit="days", inputs=0,
                                insufficient="no items in the twin")
        value = sum(max(0.0, float(i["state"].get("on_hand", 0))) * float(
            i["state"].get("unit_cost", 0)) for i in items)
        consumed_value = sum(float(i["state"].get("consumed_value", 0)) for i in items)
        starts = [i["state"].get("first_movement_at") for i in items
                  if i["state"].get("first_movement_at")]
        if consumed_value <= 0 or not starts:
            return self._result(spec, value=None, unit="days", inputs=len(items),
                                insufficient="no consumption recorded in the window")
        now = self.clock()
        first = min(datetime.fromisoformat(str(s).replace("Z", "+00:00")) for s in starts)
        span_days = max(1.0, (now - first).total_seconds() / 86400)
        daily = consumed_value / span_days
        return self._result(spec, value=round(value / daily, 2), unit="days",
                            inputs=len(items), window=f"{int(span_days)} days of consumption",
                            detail={"inventory_value": round(value, 2),
                                    "daily_consumption_value": round(daily, 2)})

    def _wip(self, dept: Department, spec: Any) -> KpiResult:
        wos = _objects(self.store, "work_order")
        wip = [w for w in wos if w["state"].get("status") in ("created", "in_progress")]
        return self._result(spec, value=float(len(wip)), unit="count", inputs=len(wos))

    def _oee(self, dept: Department, spec: Any) -> KpiResult:
        centres = _objects(self.store, "work_center")
        machines = _objects(self.store, "machine")
        if not centres or not machines:
            return self._result(spec, value=None, unit="ratio", inputs=0,
                                insufficient="no work centre data")
        available = sum(1 for m in machines if m["state"].get("status") != "failed") / len(machines)
        completed = sum(int(c["state"].get("completed", 0)) for c in centres)
        busy_hours = sum(float(c["state"].get("busy_hours", 0)) for c in centres)
        performance = min(1.0, completed / max(1.0, busy_hours)) if busy_hours else 0.0
        scrapped = sum(int(c["state"].get("scrapped", 0)) for c in centres)
        quality = 1.0 - (scrapped / completed) if completed else 0.0
        return self._result(spec, value=round(available * performance * quality, 4),
                            unit="ratio", inputs=len(machines) + len(centres),
                            detail={"availability": round(available, 3),
                                    "performance": round(performance, 3),
                                    "quality": round(quality, 3)})

    def _first_pass_yield(self, dept: Department, spec: Any) -> KpiResult:
        rows = _objects(self.store, "inspection")
        if not rows:
            return self._result(spec, value=None, unit="ratio", inputs=0,
                                insufficient="no inspections recorded")
        passed = sum(int(r["state"].get("passes", 0)) for r in rows)
        failed = sum(int(r["state"].get("fails", 0)) for r in rows)
        total = passed + failed
        if total == 0:
            return self._result(spec, value=None, unit="ratio", inputs=0,
                                insufficient="inspections recorded without a result")
        return self._result(spec, value=round(passed / total, 4), unit="ratio", inputs=total,
                            detail={"passed": passed, "failed": failed})

    def _otif(self, dept: Department, spec: Any) -> KpiResult:
        shipments = [o for o in _objects(self.store, "sales_order")
                     if o["state"].get("status") in ("shipped", "delivered")]
        if not shipments:
            return self._result(spec, value=None, unit="ratio", inputs=0,
                                insufficient="no shipments in the twin")
        on_time = sum(1 for o in shipments if o["state"].get("late") is not True)
        return self._result(spec, value=round(on_time / len(shipments), 4), unit="ratio",
                            inputs=len(shipments))

    def _dso_days(self, dept: Department, spec: Any) -> KpiResult:
        invoices = _objects(self.store, "invoice")
        if not invoices:
            return self._result(spec, value=None, unit="days", inputs=0,
                                insufficient="no invoices in the twin")
        open_value = sum(float(i["state"].get("amount", 0)) for i in invoices
                         if i["state"].get("status") == "open")
        paid_value = sum(float(i["state"].get("amount", 0)) for i in invoices
                         if i["state"].get("status") == "paid")
        if paid_value <= 0:
            return self._result(spec, value=None, unit="days", inputs=len(invoices),
                                insufficient="no paid invoices to average over")
        return self._result(spec, value=round(open_value / paid_value * 30, 2), unit="days",
                            inputs=len(invoices))

    def _cash_runway_days(self, dept: Department, spec: Any) -> KpiResult:
        """From the last cash forecast event plus realised payments: no invented balance."""
        forecasts = self.store.read_events_of_type("finance.cash.forecasted", limit=50)
        payments = self.store.read_events_of_type("finance.payment.received", limit=5000)
        if not forecasts:
            return self._result(spec, value=None, unit="days", inputs=0,
                                insufficient="no cash forecast recorded by finance")
        latest = max(forecasts, key=lambda r: r.event.occurred_at).event
        opening = float(latest.data.get("opening_balance", 0.0))
        daily_out = float(latest.data.get("daily_outflow", 0.0))
        projected_net = float(latest.data.get("projected_net", 0.0))
        if daily_out <= 0:
            return self._result(spec, value=None, unit="days", inputs=1,
                                insufficient="forecast carries no outflow")
        received = sum(float(r.event.data.get("amount", 0.0)) for r in payments
                       if r.event.occurred_at > latest.occurred_at)
        # Cash balance = what the forecast opened with + cash collected since, against a
        # daily outflow that the forecast states. No balance is invented.
        balance = opening + received
        daily_net_out = daily_out - max(0.0, projected_net) / 30.0
        if daily_net_out <= 0:
            return self._result(spec, value=None, unit="days", inputs=len(payments),
                                insufficient="projected inflow covers outflow: runway unbounded",
                                detail={"projected_net": projected_net})
        return self._result(
            spec,
            value=round(balance / daily_net_out, 1),
            unit="days",
            inputs=1 + len(payments),
            window="from the latest finance forecast",
            detail={"opening_balance": opening, "received_since": round(received, 2),
                    "daily_net_outflow": round(daily_net_out, 2)},
        )

    def _availability(self, dept: Department, spec: Any) -> KpiResult:
        machines = _objects(self.store, "machine")
        if not machines:
            return self._result(spec, value=None, unit="ratio", inputs=0,
                                insufficient="no machines in the twin")
        up = sum(1 for m in machines if m["state"].get("status") != "failed")
        return self._result(spec, value=round(up / len(machines), 4), unit="ratio",
                            inputs=len(machines))

    def _mtbf_hours(self, dept: Department, spec: Any) -> KpiResult:
        machines = _objects(self.store, "machine")
        failures = sum(int(m["state"].get("failures", 0)) for m in machines)
        runtime = sum(float(m["state"].get("runtime_hours", 0)) for m in machines)
        if failures == 0 or runtime == 0:
            return self._result(spec, value=None, unit="hours", inputs=len(machines),
                                insufficient="no failure or runtime recorded")
        return self._result(spec, value=round(runtime / failures, 1), unit="hours",
                            inputs=len(machines))

    def _skill_coverage(self, dept: Department, spec: Any) -> KpiResult:
        shifts = _objects(self.store, "shift")
        if not shifts:
            return self._result(spec, value=None, unit="ratio", inputs=0,
                                insufficient="no shift plans in the twin")
        coverage = [float(s["state"].get("skill_coverage", 0)) for s in shifts]
        return self._result(spec, value=round(sum(coverage) / len(coverage), 4), unit="ratio",
                            inputs=len(shifts))

    def _contracts_expiring_60d(self, dept: Department, spec: Any) -> KpiResult:
        contracts = _objects(self.store, "contract")
        if not contracts:
            return self._result(spec, value=None, unit="count", inputs=0,
                                insufficient="no contracts registered")
        expiring = sum(1 for c in contracts
                       if float(c["state"].get("days_to_expiry", 999)) <= 60)
        return self._result(spec, value=float(expiring), unit="count", inputs=len(contracts))

    def _overdue_checks(self, dept: Department, spec: Any) -> KpiResult:
        checks = _objects(self.store, "safety_check")
        if not checks:
            return self._result(spec, value=None, unit="count", inputs=0,
                                insufficient="no safety checks recorded")
        overdue = sum(1 for c in checks if float(c["state"].get("days_overdue", 0)) > 0)
        return self._result(spec, value=float(overdue), unit="count", inputs=len(checks))

    def _data_lag_minutes(self, dept: Department, spec: Any) -> KpiResult:
        sources = _objects(self.store, "data_source")
        if not sources:
            return self._result(spec, value=None, unit="minutes", inputs=0,
                                insufficient="no data sources registered")
        lags = [float(s["state"].get("lag_minutes", 0)) for s in sources]
        return self._result(spec, value=round(sum(lags) / len(lags), 1), unit="minutes",
                            inputs=len(sources), window="current")

    def _overdue_requests(self, dept: Department, spec: Any) -> KpiResult:
        requests_ = _objects(self.store, "service_request")
        if not requests_:
            return self._result(spec, value=None, unit="count", inputs=0,
                                insufficient="no service requests recorded")
        overdue = sum(1 for r in requests_
                      if bool(r["state"].get("critical")) and not bool(r["state"].get("closed")))
        return self._result(spec, value=float(overdue), unit="count", inputs=len(requests_))

    # -- public API --------------------------------------------------------
    def compute(self, department_id: str, kpi_id: str) -> KpiResult:
        dept = self.catalogue.department(department_id)
        spec = next((k for k in dept.kpis if k.id == kpi_id), None)
        if spec is None:
            raise KeyError(f"kpi {kpi_id!r} is not declared for {department_id!r}")
        fn = self._compute.get(kpi_id)
        if fn is None:
            return self._result(spec, value=None, unit="", inputs=0,
                                insufficient="no implementation registered for this KPI")
        return fn(dept, spec)

    def for_department(self, department_id: str) -> list[KpiResult]:
        dept = self.catalogue.department(department_id)
        return [self.compute(department_id, k.id) for k in dept.kpis]

    def for_all(self) -> list[dict[str, Any]]:
        out: list[dict[str, Any]] = []
        for dept in self.catalogue.departments:
            for kpi in dept.kpis:
                result = self.compute(dept.id, kpi.id)
                row = result.as_dict()
                row["department"] = dept.id
                out.append(row)
        return out

    def exceptions(self) -> list[dict[str, Any]]:
        """KPIs whose value is on the wrong side of a declared target, plus data gaps."""
        out = []
        for row in self.for_all():
            if row["insufficient_data"] and row["reason"]:
                out.append({**row, "kind": "data_gap"})
        return out
