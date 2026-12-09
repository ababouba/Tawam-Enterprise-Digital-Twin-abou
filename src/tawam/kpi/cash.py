"""The cash view: what a purchase does to projected cash, before anyone commits to it (F-603).

SPDX-License-Identifier: Apache-2.0

F-603 accepts on one sentence — *purchase changes projected cash* — and the sentence is easy to
fake. A chart that draws a line moving down when a purchase proposal exists proves nothing; the
line has to be *computed*, from cash the twin can source, and the number has to be the same one
the finance KPI reports.

So there are two functions and one rule:

* :func:`cash_position` is the only place that turns evidence into a cash number. It reads the
  latest ``finance.cash.forecasted`` event (opening balance, daily outflow, projected net),
  adds payments received since, and states each input with the event it came from. A missing
  forecast is ``insufficient_data`` with a reason — never a zero balance.
* :func:`project` re-runs that computation with an extra outflow applied and reports the
  **difference**, so a screen can say "this purchase costs 11.9 days of coverage" without
  pretending it knows the balance tomorrow.
* :func:`purchase_impact` answers for one *pending* proposal and never executes it. Asking what
  a decision costs must not be the decision.

The runway formula is deliberately the same one the KPI engine uses (``_cash_runway_days``):
``balance / (daily_outflow - projected_inflow/30)``. Two formulas for the same question is how
a dashboard and a report start disagreeing, so :func:`cash_position` computes the same way and a
test pins the two against each other.
"""

from __future__ import annotations

from collections.abc import Callable, Iterable
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any

from tawam.contracts import utc_now
from tawam.store.base import Store

#: Which proposal actions put money out of the door, and where the amount lives on the proposal.
#: An action not listed here is not a cash outflow, and the report says so instead of guessing
#: from a name that merely sounds financial.
OUTFLOW_ACTIONS: dict[str, tuple[str, ...]] = {
    "purchasing.requisition.create": ("amount", "total", "value"),
    "purchasing.supplier.message": (),          # a chaser costs nothing but time
    "finance.reminder.send": (),
    "planning.schedule.change": (),
    "maintenance.window.request": ("cost", "amount"),
    "manufacturing.simulate_extra_shift": ("cost", "amount"),
}

#: Actions that bring cash in. Kept separate so a screen can show both directions honestly.
INFLOW_ACTIONS: dict[str, tuple[str, ...]] = {
    "finance.collect": ("amount",),
    "sales.invoice.issue": ("amount", "total"),
}


@dataclass
class CashPosition:
    """Cash as the twin can source it, with every input named."""

    as_of: datetime
    balance: float | None = None
    daily_outflow: float | None = None
    daily_net_outflow: float | None = None
    runway_days: float | None = None
    insufficient: str = ""
    inputs: list[dict[str, Any]] = field(default_factory=list)

    @property
    def known(self) -> bool:
        return not self.insufficient and self.runway_days is not None

    def as_dict(self) -> dict[str, Any]:
        return {
            "as_of": self.as_of.isoformat(),
            "balance": None if self.balance is None else round(self.balance, 2),
            "daily_outflow": None if self.daily_outflow is None else round(self.daily_outflow, 2),
            "daily_net_outflow": (None if self.daily_net_outflow is None
                                  else round(self.daily_net_outflow, 2)),
            "runway_days": None if self.runway_days is None else round(self.runway_days, 1),
            "known": self.known,
            "insufficient_data": bool(self.insufficient),
            "reason": self.insufficient,
            "inputs": self.inputs,
        }


def _instant(as_of: datetime | Callable[[], datetime] | None) -> datetime:
    """Accept an instant or a clock. A bound method passed as `as_of` is a mistake the twin
    should absorb, not one that surfaces as "a function has no isoformat" three frames later."""
    if as_of is None:
        return utc_now()
    return as_of() if callable(as_of) else as_of


def cash_position(store: Store, *, as_of: datetime | Callable[[], datetime] | None = None,
                  extra_outflow: float = 0.0) -> CashPosition:
    """Balance and runway from the latest forecast plus realised receipts.

    ``extra_outflow`` is what a proposed decision would commit; it is subtracted from the
    balance, because a committed purchase is money the company can no longer spend elsewhere.
    """
    now = _instant(as_of)
    forecasts = store.read_events_of_type("finance.cash.forecasted", limit=50)
    if not forecasts:
        return CashPosition(as_of=now, insufficient="finance has recorded no cash forecast")

    latest = max(forecasts, key=lambda record: record.event.occurred_at)
    opening = float(latest.event.data.get("opening_balance", 0.0) or 0.0)
    daily_out = float(latest.event.data.get("daily_outflow", 0.0) or 0.0)
    projected_net = float(latest.event.data.get("projected_net", 0.0) or 0.0)

    payments = store.read_events_of_type("finance.payment.received", limit=5000)
    received = sum(float(record.event.data.get("amount", 0.0) or 0.0) for record in payments
                   if record.event.occurred_at > latest.event.occurred_at)

    inputs = [
        {"name": "opening_balance", "value": round(opening, 2), "unit": "currency",
         "from": f"event:{latest.event.event_id}", "at": latest.event.occurred_at.isoformat()},
        {"name": "payments_received_since", "value": round(received, 2), "unit": "currency",
         "from": f"{sum(1 for p in payments if p.event.occurred_at > latest.event.occurred_at)}"
                 f" finance.payment.received events"},
    ]
    if extra_outflow:
        inputs.append({"name": "committed_outflow", "value": round(extra_outflow, 2),
                       "unit": "currency", "from": "the proposal under consideration"})

    balance = opening + received - extra_outflow
    daily_net_out = daily_out - max(0.0, projected_net) / 30.0
    if daily_out <= 0:
        return CashPosition(as_of=now, balance=balance, daily_outflow=daily_out,
                            daily_net_outflow=daily_net_out, inputs=inputs,
                            insufficient="the forecast states no outflow")
    if daily_net_out <= 0:
        return CashPosition(as_of=now, balance=balance, daily_outflow=daily_out,
                            daily_net_outflow=daily_net_out, inputs=inputs,
                            insufficient="projected inflow covers outflow: runway unbounded")
    return CashPosition(as_of=now, balance=balance, daily_outflow=daily_out,
                        daily_net_outflow=daily_net_out, runway_days=balance / daily_net_out,
                        inputs=inputs)


@dataclass
class Projection:
    """A position, an alternative position, and the difference between them."""

    baseline: CashPosition
    proposed: CashPosition
    outflow: float = 0.0
    note: str = ""

    def as_dict(self) -> dict[str, Any]:
        def delta(key: str) -> float | None:
            before = getattr(self.baseline, key)
            after = getattr(self.proposed, key)
            if before is None or after is None:
                return None
            return round(after - before, 2)

        return {
            "outflow": round(self.outflow, 2),
            "baseline": self.baseline.as_dict(),
            "proposed": self.proposed.as_dict(),
            "delta": {"balance": delta("balance"), "runway_days": delta("runway_days")},
            "changes": self.baseline.known != self.proposed.known or bool(
                delta("runway_days")),
            "note": self.note,
        }


def project(store: Store, outflow: float,
            *, as_of: datetime | Callable[[], datetime] | None = None) -> Projection:
    """What spending ``outflow`` would do to the runway, with both sides computed the same way."""
    now = _instant(as_of)
    baseline = cash_position(store, as_of=now)
    if not baseline.known:
        return Projection(baseline=baseline, proposed=baseline, outflow=outflow,
                          note=f"nothing to compare: {baseline.insufficient}")
    proposed = cash_position(store, as_of=now, extra_outflow=outflow)
    return Projection(baseline=baseline, proposed=proposed, outflow=outflow)


# ---------------------------------------------------------------------------
# one purchase, as a proposal holds it
# ---------------------------------------------------------------------------


class UnknownProposal(LookupError):
    """The proposal named is not in the twin; the impact of nothing cannot be computed."""


def _amount_from(params: dict[str, Any], keys: Iterable[str]) -> float | None:
    for key in keys:
        value = params.get(key)
        if value is None:
            continue
        try:
            return float(value)
        except (TypeError, ValueError):
            continue
    return None


def purchase_impact(store: Store, proposal_id: str, *,
                    clock: Callable[[], datetime] = utc_now) -> dict[str, Any]:
    """The cash effect of one proposal, **without deciding it**.

    Two refusals guard the answer. A proposal that is not pending has no future effect — it
    either happened or was refused — so asking what it *would* cost is a question about a
    decision already taken, and the report says ``already_decided`` instead of a number. An
    action whose amount is not on the proposal is reported as ``amount_unknown``, never
    estimated from a name or from an average.
    """
    proposal = store.get_proposal(proposal_id)
    if proposal is None:
        raise UnknownProposal(proposal_id)

    action = str(proposal.get("action") or "")
    params = proposal.get("params") or {}
    if isinstance(params, str):
        import json

        params = json.loads(params or "{}")

    status = str(proposal.get("status") or "")
    if status != "pending":
        return {
            "proposal_id": proposal_id, "action": action, "status": status,
            "outflow": None, "computed": False,
            "reason": f"the proposal is {status}: its effect is no longer projected cash but "
                      f"recorded history",
        }

    # An action with no amount field is declared to have no cash effect: a chaser costs time,
    # not money. Saying "the amount is unknown" there would invite someone to supply one.
    if action not in OUTFLOW_ACTIONS or not OUTFLOW_ACTIONS[action]:
        return {
            "proposal_id": proposal_id, "action": action, "status": status,
            "outflow": None, "computed": False,
            "reason": f"{action} is not declared as a cash outflow; the twin does not guess "
                      f"from a name that sounds financial",
        }

    amount = _amount_from(params, OUTFLOW_ACTIONS[action])
    if amount is None:
        return {
            "proposal_id": proposal_id, "action": action, "status": status,
            "outflow": None, "computed": False,
            "reason": f"the proposal does not state an amount; fields tried: "
                      f"{', '.join(OUTFLOW_ACTIONS[action]) or 'none for this action'}",
        }

    projection = project(store, amount, as_of=clock())
    return {
        "proposal_id": proposal_id, "action": action, "status": status,
        "subject": params.get("subject") or params.get("item_id") or "",
        "outflow": amount, "computed": True, "reason": "",
        **projection.as_dict(),
    }


def scheduled_outflows(store: Store, *, limit: int = 500) -> dict[str, Any]:
    """Committed purchases not yet paid, as a standing outflow the runway has to survive."""
    rows = store.list_object_states("purchase_order", limit=limit)
    open_total = 0.0
    counted = 0
    for row in rows:
        state = row.get("state") or {}
        if state.get("status") in ("received", "cancelled"):
            continue
        if state.get("received_at"):
            continue
        try:
            open_total += float(state.get("amount") or 0.0)
            counted += 1
        except (TypeError, ValueError):
            continue
    return {
        "open_purchase_orders": counted,
        "open_purchase_value": round(open_total, 2),
        "statement": "these are orders already sent; they are money the runway must survive, "
                     "not money a proposal is asking for",
    }
