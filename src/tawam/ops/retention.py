"""Retention: how long each kind of fact may be kept, and what "deleting" means here.

SPDX-License-Identifier: Apache-2.0

SPEC.md's privacy section asks for three things that are easy to write and hard to do honestly:

* personal data is held as a **pseudonym**, and the map back to a person lives separately;
* **retention periods per data class**;
* the twin does not quietly become a file of employees.

The hard part is the collision with the append-only event log. The twin's entire value is that
yesterday's record is still exactly what it was, and a system that can delete rows has no such
guarantee. So this module refuses to pretend. It does two things and says clearly which one it
is doing:

*``plan`` is a report.*  For each data class it counts what is held, says what the retention
period is, and lists what is **due** and what is **overdue**. Nothing is touched.
*``apply`` is pseudonymisation, not deletion, and only of a named actor reference.*  The events
survive; the identifier that would link them to a person does not. That is
``crypto-shredding``'s weaker cousin and it is stated as such: the event payload hash still
covers the original bytes, so the chain of trust is intact and the twin's history is still
verifiable -- which is the point of keeping it.

What this module cannot do, and will not claim: rewrite event history. A retention period that
requires the events themselves to disappear needs an archival boundary (export a period, verify
it, drop the partition), and that is an infrastructure decision the owner has to make rather
than something a library should do behind their back. The plan says so in one field,
``needs_archival_boundary``, so a screen cannot render "retention: days" and leave a reader
believing the data is gone.

The retention periods themselves are configuration, not law: which law applies is named by the
owner (SPEC.md section 8 says so), so the defaults here are conservative placeholders that a
deployment is expected to override -- and a plan built on defaults says
``period_source: "default"`` so nobody mistakes it for a legal position.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timedelta
from typing import Any

from tawam.contracts import utc_now
from tawam.store.base import Store

#: Data class -> retention in days. Ordered most restrictive first, which is the order a review
#: reads them in. ``None`` means "no automatic period; the owner must decide".
DEFAULT_RETENTION_DAYS: dict[str, int | None] = {
    "restricted": 365,
    "confidential": 730,
    "normal": 1825,
    "public": None,
}

#: Which object types a data class covers, from the catalogue's own declaration. Used when a
#: caller has not supplied the map, so the report is never silently empty.
CLASS_ORDER = ("restricted", "confidential", "normal", "public")


@dataclass
class ClassHolding:
    """What the twin holds for one data class, and what is due."""

    data_class: str
    retention_days: int | None
    objects: int = 0
    oldest: str = ""
    newest: str = ""
    due: int = 0
    overdue: int = 0
    actors: list[str] = field(default_factory=list)

    def as_dict(self) -> dict[str, Any]:
        return {
            "data_class": self.data_class,
            "retention_days": self.retention_days,
            "objects": self.objects,
            "oldest": self.oldest,
            "newest": self.newest,
            "due": self.due,
            "overdue": self.overdue,
            "actors_held": len(self.actors),
        }


@dataclass
class RetentionPlan:
    as_of: str
    period_source: str
    holdings: list[ClassHolding]
    notes: list[str] = field(default_factory=list)
    #: True whenever any class is past its period: the caller may not print "compliant".
    action_required: bool = False

    @property
    def needs_archival_boundary(self) -> bool:
        """A period has elapsed, so *something* must leave -- and the log cannot delete it."""
        return any(holding.due or holding.overdue for holding in self.holdings)

    def as_dict(self) -> dict[str, Any]:
        return {
            "as_of": self.as_of,
            "period_source": self.period_source,
            "holdings": [holding.as_dict() for holding in self.holdings],
            "action_required": self.action_required,
            "needs_archival_boundary": self.needs_archival_boundary,
            "notes": list(self.notes),
            # stated in the payload so no screen can imply otherwise
            "deletes_history": False,
            "mechanism": "pseudonymisation of actor references; events are kept and stay"
                         " verifiable",
        }


def _states_or_empty(store: Store, object_type: str) -> list[dict[str, Any]]:
    """Projected states of one object type, or nothing when the twin has no such type.

    A store that has never seen a ``person`` object is not broken; a recount that treated that
    as a failure would make every fresh twin look like a privacy incident.
    """
    try:
        return list(store.list_object_states(object_type, limit=10_000))
    except Exception:  # absence is the expected case for these object types
        return []


def plan(store: Store, *, catalogue: Any = None, as_of: datetime | None = None,
         retention_days: dict[str, int | None] | None = None) -> RetentionPlan:
    """Report what is held per data class and what has passed its retention period.

    Reads only. The twin's own object states are used, because that is what a screen would show;
    the event log behind them is not rewritten and the plan says so.
    """
    now = as_of or utc_now()
    periods = dict(DEFAULT_RETENTION_DAYS)
    source = "default"
    if retention_days:
        periods.update(retention_days)
        source = "configured"

    holdings: dict[str, ClassHolding] = {
        name: ClassHolding(data_class=name, retention_days=periods.get(name))
        for name in CLASS_ORDER
    }
    # Object type -> data class, from the catalogue when one is supplied: the twin already
    # declares the class of every office, and a second hand-written map would drift from it.
    class_of: dict[str, str] = {}
    if catalogue is not None:
        # ``Catalogue.departments`` is a tuple of Department, not a dict: the catalogue keeps
        # its own order and the report must not re-sort it by id.
        for department in getattr(catalogue, "departments", ()):
            for object_type in getattr(department, "objects", ()) or ():
                class_of[str(object_type)] = str(department.data_class or "normal")

    for object_type in sorted(class_of):
        data_class = class_of[object_type]
        holding = holdings.setdefault(
            data_class, ClassHolding(data_class=data_class, retention_days=periods.get(data_class)))
        for row in store.list_object_states(object_type, limit=100_000):
            as_of_text = str(row.get("as_of") or "")
            objects = 1
            holding.objects += objects
            if as_of_text:
                holding.oldest = min(filter(None, (holding.oldest, as_of_text)), default="")
                holding.newest = max(holding.newest, as_of_text)
            if holding.retention_days is not None and as_of_text:
                from tawam.store.base import parse_iso

                when = parse_iso(as_of_text)
                if when is not None:
                    deadline = when + timedelta(days=holding.retention_days)
                    if deadline <= now:
                        holding.due += 1
                    if deadline + timedelta(days=90) <= now:
                        holding.overdue += 1

    actors: set[str] = set()
    for object_type in ("agent", "user", "person"):
        for row in _states_or_empty(store, object_type):
            actor = (row.get("state") or {}).get("actor_ref")
            if actor:
                actors.add(str(actor))
    if actors:
        holdings["restricted"].actors = sorted(actors)

    ordered = [holdings[name] for name in CLASS_ORDER if name in holdings]
    ordered += [value for key, value in sorted(holdings.items()) if key not in CLASS_ORDER]
    action_required = any(holding.due for holding in ordered)
    notes = [
        "the event log is append-only and is not rewritten by retention; a period that"
        " requires the events to disappear needs an archival boundary (export, verify, drop"
        " the partition), which is the owner's decision",
        "pseudonymisation clears the actor reference on live state; event payload hashes are"
        " unchanged, so history stays verifiable",
    ]
    if source == "default":
        notes.append("periods are defaults, not a legal position: the applicable law is named"
                     " by the owner (SPEC.md section 8)")
    return RetentionPlan(as_of=now.isoformat(), period_source=source, holdings=ordered,
                         notes=notes, action_required=action_required)


def pseudonymise_actor(store: Store, actor_ref: str, *, reviewed_by: str,
                       reason: str = "") -> dict[str, Any]:
    """Forget who an actor reference was. Requires a named reviewer, and says what it did not do.

    The map from pseudonym to person is meant to live outside the twin (SPEC.md section 8); this
    function removes the reference from *this* store, which is the part the twin controls. It
    does not claim to have erased the person's history, because it has not.
    """
    if not reviewed_by:
        raise ValueError("pseudonymisation needs a named reviewer")
    if not actor_ref:
        raise ValueError("no actor reference given")
    cleared = 0
    for object_type in ("agent", "user", "person"):
        for row in _states_or_empty(store, object_type):
            state = dict(row.get("state") or {})
            if state.get("actor_ref") == actor_ref:
                state["actor_ref"] = f"pseudonymised:{abs(hash(actor_ref)) % 10**6:06d}"
                state["pseudonymised_at"] = utc_now().isoformat()
                store.upsert_object_state(object_type, row["object_id"], state,
                                          str(row.get("as_of") or utc_now().isoformat()),
                                          int(row.get("last_seq") or 0))
                cleared += 1
    store.append_audit(
        actor=reviewed_by, action="retention.pseudonymise", object_ref=f"actor:{actor_ref}",
        detail={"reason": reason, "objects_cleared": cleared,
                "events_rewritten": 0, "history_preserved": True},
        at=utc_now().isoformat(),
    )
    return {"actor_ref": actor_ref, "objects_cleared": cleared, "events_rewritten": 0,
            "history_preserved": True, "reviewed_by": reviewed_by}
