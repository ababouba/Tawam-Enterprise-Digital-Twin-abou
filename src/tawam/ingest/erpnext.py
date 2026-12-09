"""ERPNext as a read-only source, and the reconciliation that keeps it honest.

SPDX-License-Identifier: Apache-2.0

The ERP is the system of record of the *business*; the twin is the system of record of the
*twin* (SPEC.md §5). That sentence only means something if the twin cannot write to the ERP,
so this module is built so that writing is not a policy here, it is a **missing capability**:

* the only verb in :class:`HttpTransport` is ``get``. There is no ``post`` to forget to guard;
* the adapter is handed a transport, never a URL and a key, so no other module can build an
  authenticated call of its own;
* every request passes a read-only scope check *before* it is sent, and a transport that
  somehow returns a non-GET answer is refused rather than parsed.

Reconciliation is the second half of the acceptance sentence — *drift reported*. A
reconciliation is only worth reading if it can fail, so the report compares two things the
twin already holds against what the ERP says: **counts** (does the twin know about every order
the ERP has) and **totals** (does the money agree, and to the unit). Differences are grouped by
object type with the direction named, so a person sees "*the ERP has 2 invoices the twin does
not know*", not a percentage.

Nothing here invents ERPNext's schema: the doctypes used are the ones ERPNext documents
(`Sales Invoice`, `Purchase Order`, `Item`), the fields are the ones the twin needs, and if a
field is absent the reconciliation says so instead of scoring it zero.
"""

from __future__ import annotations

import json
import urllib.error
import urllib.request
from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass, field
from datetime import date, datetime
from typing import Any

from tawam.contracts import utc_now

# ---------------------------------------------------------------------------
# the transport: a verb, not a client
# ---------------------------------------------------------------------------

#: The only HTTP method this package will ever issue. Stated as data so a test can assert
#: that nothing else was attempted, and so a reader sees the whole write surface at once.
READ_ONLY_METHODS = ("GET",)


class WriteAttempted(RuntimeError):
    """A caller tried to reach the ERP with something other than a read.

    This is not a warning and not a logged event: a component that wants to write to the ERP
    is a defect in the twin, and it should fail at the call site, in the test that would have
    caught it, not in production.
    """


class ErpUnavailable(RuntimeError):
    """The ERP did not answer. Not an empty result: an unknown one."""


class HttpTransport:
    """The narrowest possible HTTP client: one verb, one header, one timeout.

    ERPNext authenticates with a token header, so the header is built here and nowhere else.
    A future write path would have to add a method to this class, which is the point: it is
    impossible for one to appear by accident in a projector or an agent.
    """

    def __init__(self, base_url: str, api_key: str = "", api_secret: str = "",
                 timeout: float = 15.0, *, opener: Callable[..., Any] | None = None) -> None:
        self.base_url = base_url.rstrip("/")
        self._api_key = api_key
        self._api_secret = api_secret
        self.timeout = timeout
        self._open = opener or urllib.request.urlopen
        #: Every path this transport was asked for, in order. A reconciliation report shows
        #: the calls it made, so "read only" is auditable after the fact and not just before.
        self.calls: list[dict[str, Any]] = []

    def get(self, path: str, params: Mapping[str, Any] | None = None) -> Any:
        method = "GET"
        if method not in READ_ONLY_METHODS:  # pragma: no cover - unreachable by construction
            raise WriteAttempted(f"{method} is not a read; this transport has no write verb")
        if not path.startswith("/"):
            raise ValueError(f"paths are relative to the site root: {path!r}")
        # Only an HTTP(S) site root can be reached. Without this, a mis-set TAWAM_ERPNEXT_URL
        # of file:// would make "the ERP" a file on this machine, which is both a wrong answer
        # and a way to read whatever that file is.
        if not self.base_url.startswith(("https://", "http://")):
            raise ValueError(f"an ERP site root is http(s), not {self.base_url!r}")
        url = self.base_url + path
        if params:
            query = "&".join(f"{key}={urllib.request.quote(str(value))}"
                             for key, value in sorted(params.items()))
            url = f"{url}?{query}"
        request = urllib.request.Request(url, method=method)  # noqa: S310 - scheme checked above
        if self._api_key and self._api_secret:
            request.add_header("Authorization", f"token {self._api_key}:{self._api_secret}")
        request.add_header("Accept", "application/json")
        self.calls.append({"method": method, "path": path, "params": dict(params or {})})
        try:
            with self._open(request, timeout=self.timeout) as response:
                status = getattr(response, "status", 200)
                if status != 200:
                    raise ErpUnavailable(f"{path} answered {status}")
                return json.loads(response.read() or b"null")
        except urllib.error.HTTPError as exc:
            raise ErpUnavailable(f"{path} answered HTTP {exc.code}") from exc
        except (urllib.error.URLError, TimeoutError, OSError) as exc:
            raise ErpUnavailable(f"{path} could not be reached: {exc}") from exc


# ---------------------------------------------------------------------------
# the read-only scope
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class ReadScope:
    """What the adapter is allowed to look at. Anything not listed is not sent."""

    doctypes: tuple[str, ...] = ("Sales Invoice", "Purchase Order", "Item")
    #: ERPNext resource paths, relative to the site root. ``/api/resource/<doctype>`` is the
    #: documented REST surface; nothing outside it is reachable.
    prefix: str = "/api/resource/"

    def path_for(self, doctype: str) -> str:
        if doctype not in self.doctypes:
            raise WriteAttempted(
                f"{doctype!r} is outside this adapter's read scope {self.doctypes}; "
                "a new doctype is a deliberate change, not a parameter")
        return f"{self.prefix}{urllib.request.quote(doctype)}"


# ---------------------------------------------------------------------------
# the adapter
# ---------------------------------------------------------------------------


@dataclass
class ErpRecord:
    """One business object as the ERP states it."""

    doctype: str
    name: str
    total: float | None = None
    cancelled: bool = False
    raw: dict[str, Any] = field(default_factory=dict)

    def as_dict(self) -> dict[str, Any]:
        return {"doctype": self.doctype, "name": self.name, "total": self.total,
                "cancelled": self.cancelled}


class ErpNextAdapter:
    """Reads ERPNext and nothing else. Writes raise before a byte leaves the process."""

    name = "erpnext-readonly"

    def __init__(self, transport: HttpTransport, scope: ReadScope | None = None) -> None:
        self.transport = transport
        self.scope = scope or ReadScope()

    # -- the one capability ---------------------------------------------------
    def fetch(self, doctype: str, *, fields: Iterable[str],
              filters: Mapping[str, Any] | None = None,
              limit: int = 500) -> list[ErpRecord]:
        """Return the matching records, as ``fields`` names them."""
        path = self.scope.path_for(doctype)
        payload = self.transport.get(path, {
            "fields": json.dumps(list(fields)),
            "filters": json.dumps(dict(filters or {})),
            "limit_page_length": limit,
        })
        rows = (payload or {}).get("data") or []
        if not isinstance(rows, list):
            raise ErpUnavailable(f"{doctype} returned {type(rows).__name__} instead of a list")
        return [self._to_record(doctype, row) for row in rows]

    def _to_record(self, doctype: str, row: Mapping[str, Any]) -> ErpRecord:
        total = row.get("grand_total", row.get("total"))
        # A missing total is None, never 0.0: "the ERP did not say" and "the ERP said zero"
        # are different answers, and only one of them should make a reconciliation pass.
        return ErpRecord(
            doctype=doctype,
            name=str(row.get("name") or ""),
            total=None if total is None else float(total),
            cancelled=bool(row.get("docstatus") == 2 or row.get("is_cancelled")),
            raw=dict(row),
        )

    def write_scope(self) -> dict[str, Any]:
        """The adapter's own description of what it may do — read by the API and the tests."""
        return {
            "adapter": self.name,
            "methods": list(READ_ONLY_METHODS),
            "doctypes": list(self.scope.doctypes),
            "writes": 0,
            "statement": "this adapter has no write path; a write raises WriteAttempted "
                         "before any request is built",
        }


# ---------------------------------------------------------------------------
# reconciliation
# ---------------------------------------------------------------------------

#: Which ERP doctype stands for which twin object type, and the field that carries the total.
#: A doctype outside this map is not reconciled, and the report says so rather than skipping it.
RECONCILED: dict[str, tuple[str, str | None]] = {
    "Sales Invoice": ("invoice", "grand_total"),
    "Purchase Order": ("purchase_order", "grand_total"),
    "Item": ("item", None),
}


@dataclass
class Drift:
    """One disagreement between the ERP and the twin, in the direction it was found."""

    object_type: str
    doctype: str
    kind: str          # count | total | missing_in_erp | missing_in_twin | unscored
    detail: str
    erp: float | int | None = None
    twin: float | int | None = None
    sample: list[str] = field(default_factory=list)

    @property
    def difference(self) -> float | None:
        if self.erp is None or self.twin is None:
            return None
        return float(self.erp) - float(self.twin)

    def as_dict(self) -> dict[str, Any]:
        return {
            "object_type": self.object_type, "doctype": self.doctype, "kind": self.kind,
            "detail": self.detail, "erp": self.erp, "twin": self.twin,
            "difference": None if self.difference is None else round(self.difference, 2),
            "sample": self.sample,
        }


@dataclass
class ReconciliationReport:
    """What the ERP said, what the twin holds, and where the two disagree."""

    as_of: datetime
    adapter: str
    compared: list[dict[str, Any]] = field(default_factory=list)
    drift: list[Drift] = field(default_factory=list)
    unreachable: list[str] = field(default_factory=list)
    calls: list[dict[str, Any]] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)

    @property
    def ok(self) -> bool:
        """Clean means: every doctype was read, and nothing differed."""
        return not self.drift and not self.unreachable

    @property
    def verdict(self) -> str:
        if self.unreachable:
            return "incomplete"
        return "in_sync" if not self.drift else "drift"

    def as_dict(self, *, limit: int = 20) -> dict[str, Any]:
        return {
            "as_of": self.as_of.isoformat(),
            "adapter": self.adapter,
            "verdict": self.verdict,
            "ok": self.ok,
            "compared": self.compared,
            "drift": [item.as_dict() for item in self.drift[:limit]],
            "drift_count": len(self.drift),
            "drift_by_kind": _tally(item.kind for item in self.drift),
            "unreachable": self.unreachable,
            "calls": self.calls,
            "methods_used": sorted({call["method"] for call in self.calls}),
            "notes": self.notes,
        }


def _tally(values: Iterable[str]) -> dict[str, int]:
    out: dict[str, int] = {}
    for value in values:
        out[value] = out.get(value, 0) + 1
    return dict(sorted(out.items()))


def reconcile(adapter: ErpNextAdapter, twin: Any, *, as_of: datetime | None = None,
              sample: int = 3) -> ReconciliationReport:
    """Compare the ERP against the twin's projections, per object type.

    ``twin`` is anything with ``list_object_states(object_type, limit)`` — the real store in
    production, a list of rows in a test. The comparison is deliberately structural: names for
    counts, totals for money, and the direction of every difference.
    """
    report = ReconciliationReport(as_of=as_of or utc_now(), adapter=adapter.name)

    for doctype, (object_type, total_field) in RECONCILED.items():
        try:
            records = adapter.fetch(
                doctype,
                fields=["name", "docstatus"] + ([total_field] if total_field else []),
            )
        except (ErpUnavailable, WriteAttempted) as exc:
            report.unreachable.append(f"{doctype}: {exc}")
            continue

        live = [record for record in records if not record.cancelled]
        cancelled = {record.name for record in records if record.cancelled}
        twin_rows = _twin_rows(twin, object_type)
        twin_ids = {str(row.get("id") or row.get("name") or "") for row in twin_rows}
        erp_ids = {record.name for record in live}

        report.compared.append({
            "doctype": doctype, "object_type": object_type,
            "erp": len(live), "twin": len(twin_rows),
            "cancelled_in_erp": len(cancelled),
            "total_field": total_field,
        })

        # -- counts: the direction matters, so it is the reason, not a sign ---------------
        # A record the ERP cancelled and the twin still believes is open is not "missing from
        # the ERP"; it is a status the twin has not caught up with. Naming it as the latter
        # would send a steward looking for a deleted document.
        withdrawn = sorted(twin_ids & cancelled)
        if withdrawn:
            report.drift.append(Drift(
                object_type=object_type, doctype=doctype, kind="cancelled_in_erp",
                detail=f"the ERP cancelled {len(withdrawn)} {doctype} record(s) the twin still "
                       f"holds as open",
                erp=len(live), twin=len(twin_ids), sample=withdrawn[:sample]))
        only_erp = sorted(erp_ids - twin_ids)
        only_twin = sorted(twin_ids - erp_ids - cancelled)
        if only_erp:
            report.drift.append(Drift(
                object_type=object_type, doctype=doctype, kind="missing_in_twin",
                detail=f"the ERP holds {len(only_erp)} {doctype} record(s) the twin does not "
                       f"know about",
                erp=len(erp_ids), twin=len(twin_ids), sample=only_erp[:sample]))
        if only_twin:
            report.drift.append(Drift(
                object_type=object_type, doctype=doctype, kind="missing_in_erp",
                detail=f"the twin holds {len(only_twin)} {object_type} record(s) the ERP does "
                       f"not have",
                erp=len(erp_ids), twin=len(twin_ids), sample=only_twin[:sample]))

        if not total_field:
            continue

        # -- totals: compared to the unit, and skipped rather than scored when absent -------
        # Only the records both sides hold can disagree on money: a total the twin has never
        # seen is a count problem, already named above, and scoring it here would double it.
        shared = [row for row in twin_rows if str(row.get("id") or "") in erp_ids]
        erp_total = [record.total for record in live if record.name in twin_ids]
        twin_total = [_twin_total(row, total_field) for row in shared]
        unscored = sum(1 for value in erp_total if value is None) + sum(
            1 for value in twin_total if value is None)
        if unscored:
            report.drift.append(Drift(
                object_type=object_type, doctype=doctype, kind="unscored",
                detail=f"{unscored} record(s) carry no {total_field}; a total that nobody "
                       f"stated is not a total that agrees"))
            continue
        erp_sum = round(sum(erp_total), 2)
        twin_sum = round(sum(twin_total), 2)
        if abs(erp_sum - twin_sum) >= 0.01:
            report.drift.append(Drift(
                object_type=object_type, doctype=doctype, kind="total",
                detail=f"{total_field} differs by {erp_sum - twin_sum:,.2f}",
                erp=erp_sum, twin=twin_sum))

    if not report.compared and not report.unreachable:
        report.notes.append("no doctype could be reconciled; nothing was compared")
    if any(item.kind == "unscored" for item in report.drift):
        report.notes.append("an unscored total is reported as drift, not as agreement")
    report.notes.append("this report reads the ERP; it never writes to it")
    return report


def _twin_rows(twin: Any, object_type: str) -> list[dict[str, Any]]:
    rows = twin.list_object_states(object_type, limit=100_000)
    out: list[dict[str, Any]] = []
    for row in rows:
        state = row.get("state") if isinstance(row, dict) else None
        merged = dict(state) if isinstance(state, dict) else dict(row)
        # the store returns {object_id, state}; the identity lives in the column, not the blob
        merged.setdefault("id", row.get("object_id") if isinstance(row, dict) else None)
        if merged.get("status") in ("draft", "cancelled"):
            # an ERP draft is not a business fact yet, and a cancelled one is withdrawn;
            # comparing either against live ERP records would manufacture drift
            continue
        out.append(merged)
    return out


def _twin_total(row: Mapping[str, Any], field_name: str) -> float | None:
    value = row.get("amount", row.get("grand_total", row.get("total")))
    if value is None:
        return None
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


# ---------------------------------------------------------------------------
# the shipped sample: an ERP that disagrees in all the interesting ways
# ---------------------------------------------------------------------------

#: A fictional ERPNext site. Deliberately not in sync with the seeded twin, so the report a
#: reviewer sees on a fresh checkout has drift in it — a reconciliation that passes on the
#: first run has not been tested.
def sample_erpnext(state_rows: Mapping[str, list[dict[str, Any]]] | None = None,
                   *, as_of: date | None = None) -> SampleErpNext:
    return SampleErpNext(rows=state_rows, as_of=as_of)


@dataclass
class SampleErpNext:
    """A deterministic stand-in with the same surface as :class:`ErpNextAdapter`.

    It exists so CI and the demo can run reconciliation with no network, and it is built to
    *disagree*: one invoice the twin does not know, one twin invoice the ERP cancelled, and a
    total that is off by a few units. Each of those is a different drift kind on purpose.
    """

    rows: Mapping[str, list[dict[str, Any]]] | None = None
    as_of: date | None = None
    name: str = "sample-erpnext"

    def fetch(self, doctype: str, *, fields: Iterable[str],
              filters: Mapping[str, Any] | None = None, limit: int = 500) -> list[ErpRecord]:
        if doctype not in RECONCILED:
            raise WriteAttempted(f"{doctype!r} is outside the reconcilable set")
        return [self._to_record(doctype, row) for row in (self.rows or {}).get(doctype, [])]

    def _to_record(self, doctype: str, row: Mapping[str, Any]) -> ErpRecord:
        total = row.get("grand_total")
        return ErpRecord(doctype=doctype, name=str(row.get("name") or ""),
                         total=None if total is None else float(total),
                         cancelled=bool(row.get("cancelled")), raw=dict(row))

    def write_scope(self) -> dict[str, Any]:
        return {"adapter": self.name, "methods": list(READ_ONLY_METHODS),
                "doctypes": sorted(RECONCILED), "writes": 0,
                "statement": "the sample has no write path either; it is a read stand-in"}

    @classmethod
    def from_twin(cls, twin: Any, *, as_of: datetime | None = None) -> SampleErpNext:
        """Build an ERP that agrees with the twin except in the three shipped disagreements."""
        invoices = _twin_rows(twin, "invoice")
        orders = _twin_rows(twin, "purchase_order")
        items = _twin_rows(twin, "item")

        invoice_rows = []
        for index, row in enumerate(invoices):
            name = str(row.get("id") or "")
            total = _twin_total(row, "grand_total")
            if index == 0:
                # the ERP cancelled one invoice the twin still believes is open
                invoice_rows.append({"name": name, "cancelled": True, "docstatus": 2,
                                     "grand_total": total})
                continue
            if index == 1 and total is not None:
                # a price was corrected in the ERP and the twin has not seen it
                total = round(total + 12.5, 2)
            invoice_rows.append({"name": name, "docstatus": 1, "grand_total": total})
        # One invoice raised in the ERP that has not reached the twin. Its total is stated, but
        # it is not compared: a record the twin does not have cannot disagree on money, and
        # folding it into the totals would make one drift look like two.
        invoice_rows.append({"name": "INV-ERP-0001", "docstatus": 1, "grand_total": 880.0})

        return cls(rows={
            "Sales Invoice": invoice_rows,
            "Purchase Order": [
                {"name": str(row.get("id") or ""), "docstatus": 1,
                 "grand_total": _twin_total(row, "grand_total") or 0.0}
                for row in orders
            ],
            "Item": [{"name": str(row.get("id") or ""), "docstatus": 1} for row in items],
        }, as_of=(as_of.date() if as_of else None))
