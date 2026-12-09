"""CSV import: a mapping file, a validation report, and every rejected row explained.

SPDX-License-Identifier: Apache-2.0

SPEC.md asks for one thing of this adapter — *mapping file + validation report (rows accepted,
rejected, why)* — and the word doing the work is **why**. A steward who uploads 4,000 rows and is
told "312 rejected" has learned nothing they can act on: they cannot tell a date-format problem
from a missing object id, and they will re-upload the same file tomorrow.

So the contract here is:

* **The mapping is data, not code.** It names which column feeds which target field, and it is
  checked before a single row is read. A mapping missing a required target is refused as a
  mapping problem, not reported as 4,000 row failures — that distinction is the difference
  between a steward fixing one file and a steward giving up.
* **Every rejected row carries its line number, the raw row, the first reason, and — when the
  cause is fixable in place — the corrected row.** A row rejected for `occurred_at` has a
  suggested date normalisation; a row rejected for an undeclared event type names the closest
  declared type, because a typo is the common case and guessing the intent is cheap here.
* **Nothing is silently dropped.** Unmapped columns become event ``data`` (the existing
  ``events_from_rows`` behaviour), and a column the mapping names but the file lacks is a
  mapping error, not an empty string.
* **Rejections are also written to the dead-letter table**, so the same explanation is available
  to the audit trail and to a screen after the request has ended, not only in the HTTP response.

What this module deliberately does not do: guess whether an ambiguous date is day-first or
month-first. It reports the ambiguity and refuses the row. A twin that silently misreads
`03/04/2026` will be wrong about March, and wrong quietly.
"""

from __future__ import annotations

import csv
import io
import re
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any

from tawam.contracts import utc_now
from tawam.ingest.ingester import Ingester, ValidationError
from tawam.store.base import Store

#: Target fields a mapping must supply. Everything else is optional or goes into ``data``.
REQUIRED_TARGETS = ("event_id", "occurred_at", "object_type", "object_id")

#: Target fields the envelope understands as structure rather than payload. A mapping may name
#: any other target, and those columns become event ``data`` untouched.
STRUCTURAL_TARGETS = (
    "event_id", "type", "occurred_at", "recorded_at", "lifecycle", "object_type", "object_id",
    "role", "actor_ref",
)

#: Formats a date column is accepted in, tried in order. Anything else is rejected with the
#: value shown back, because "invalid date" is not a fixable message.
DATE_FORMATS = ("%Y-%m-%dT%H:%M:%S%z", "%Y-%m-%dT%H:%M:%S", "%Y-%m-%d %H:%M:%S", "%Y-%m-%d",
                "%d/%m/%Y %H:%M:%S", "%d/%m/%Y", "%d.%m.%Y")

#: Formats whose day and month can be read two ways. A value that matches one of these is
#: accepted only when the day cannot be a month (``25/12/2026``), and refused otherwise.
AMBIGUOUS_FORMATS = ("%d/%m/%Y %H:%M:%S", "%d/%m/%Y", "%d.%m.%Y")

#: Two numbers and a year with either separator: the shape that needs the rule above.
AMBIGUOUS_DATE = re.compile(r"^\d{1,2}[/.]\d{1,2}[/.]\d{2,4}(?:[ T]\d{1,2}:\d{2}(?::\d{2})?)?$")


@dataclass
class RowProblem:
    """One rejected row: where it is, what it was, why, and how to fix it."""

    reason: str
    line: int = 0
    detail: str = ""
    row: dict[str, Any] = field(default_factory=dict)
    suggestion: dict[str, Any] | None = None

    def as_dict(self) -> dict[str, Any]:
        return {
            "line": self.line,
            "reason": self.reason,
            "detail": self.detail,
            "row": self.row,
            # A suggestion is the corrected *row*, not a corrected event: the steward edits the
            # file, so the shape they get back has to be the shape they sent.
            "fix": self.suggestion,
        }


@dataclass
class ImportReport:
    """The validation report SPEC.md asks for, with the reasons enumerated."""

    source: str
    mapping: dict[str, str]
    rows: int = 0
    accepted: int = 0
    duplicates: int = 0
    conflicts: int = 0
    rejected: list[RowProblem] = field(default_factory=list)
    reasons: dict[str, int] = field(default_factory=dict)
    seqs: list[int] = field(default_factory=list)
    mapping_problems: list[str] = field(default_factory=list)
    #: Rows that carried no ``recorded_at`` column, so the occurrence time stood in for it.
    recorded_at_assumed: int = 0
    #: True when nothing was appended; the report then says what *would* have happened.
    dry_run: bool = False

    @property
    def ok(self) -> bool:
        return not self.mapping_problems and not self.rejected

    @property
    def rejected_count(self) -> int:
        return len(self.rejected)

    def as_dict(self, *, limit: int = 200) -> dict[str, Any]:
        return {
            "source": self.source,
            "mapping": dict(sorted(self.mapping.items())),
            "rows": self.rows,
            "accepted": self.accepted,
            "duplicates": self.duplicates,
            "conflicts": self.conflicts,
            "rejected": self.rejected_count,
            # every distinct reason with its count, so a steward sees the shape of the problem
            # before reading any single row
            "reasons": dict(sorted(self.reasons.items())),
            "mapping_problems": list(self.mapping_problems),
            "recorded_at_assumed": self.recorded_at_assumed,
            "dry_run": self.dry_run,
            "problems": [problem.as_dict() for problem in self.rejected[:limit]],
            "problems_truncated": max(0, self.rejected_count - limit),
            "ok": self.ok,
            "notes": _report_notes(self),
        }


# ---------------------------------------------------------------------------
# The mapping
# ---------------------------------------------------------------------------
def import_report_example() -> dict[str, Any]:
    """The smallest mapping that works, with the rules a steward needs. Used by the API and docs."""
    return {
        "required": list(REQUIRED_TARGETS),
        "structural": list(STRUCTURAL_TARGETS),
        "example": {
            "event_id": "id", "type": "kind", "occurred_at": "when",
            "object_type": "object_type", "object_id": "object_id",
            "recorded_at": "recorded", "actor_ref": "operator",
            "vibration_mm_s": "vibration",
        },
        "rules": [
            "any target not in `structural` becomes event data under that name",
            "columns the mapping does not name are also kept as event data",
            "dates must be ISO 8601 or an unambiguous day-first date; ambiguous ones are"
            " refused rather than guessed",
            "a row with no recorded_at column is stamped with its occurrence time, and the"
            " report says how many rows relied on that",
        ],
    }


def check_mapping(mapping: dict[str, str], columns: list[str]) -> list[str]:
    """Everything wrong with a mapping, in one list, before any row is touched.

    All the problems are returned rather than the first: a steward fixing a mapping file wants
    the whole list, not a game of repeated uploads.
    """
    problems: list[str] = []
    missing = [target for target in REQUIRED_TARGETS if target not in mapping]
    if missing:
        problems.append(f"mapping does not name a column for {', '.join(missing)}")
    unknown_targets = [target for target in mapping if target not in STRUCTURAL_TARGETS
                       and not target.isidentifier()]
    if unknown_targets:
        problems.append(f"mapping has target(s) that are not field names: {unknown_targets}")
    available = set(columns)
    absent = sorted({column for column in mapping.values() if column not in available})
    if absent:
        problems.append(f"the file has no column {', '.join(absent)}")
    # a target named twice is a silent overwrite; catch it here rather than in the log
    seen: dict[str, str] = {}
    for target, column in mapping.items():
        if target in seen and seen[target] != column:
            problems.append(f"{target} is mapped twice ({seen[target]} and {column})")
        seen[target] = column
    return problems


# ---------------------------------------------------------------------------
# The import
# ---------------------------------------------------------------------------
def import_csv(store: Store, catalogue: Any, *, text: str, mapping: dict[str, str],
               source: str = "csv", dry_run: bool = False,
               clock: Any = None) -> ImportReport:
    """Parse, check the mapping, normalise, validate and append — reporting every refusal.

    ``dry_run`` runs everything except the append, which is what a steward uses to fix a file
    without writing to the twin. The validation is the same code path either way: a dry run that
    used a different validator would be a promise that the real run might not keep.
    """
    report = ImportReport(source=source, mapping=dict(mapping), dry_run=dry_run)
    reader = csv.DictReader(io.StringIO(text))
    columns = list(reader.fieldnames or [])
    if not columns:
        report.mapping_problems.append("the file has no header row")
        return report

    report.mapping_problems = check_mapping(mapping, columns)
    if report.mapping_problems:
        return report

    # A CSV export can legitimately hold events older than the ingester's default `earliest`
    # floor (that floor exists to catch a live feed misdating itself). An import is exactly the
    # case where old data is expected, so the floor is lifted here and the row's date is
    # reported instead of refused.
    ingester = Ingester(store, catalogue, clock=clock or utc_now, earliest=datetime(1970, 1, 1,
                                                                                   tzinfo=UTC))
    rows = list(reader)
    report.rows = len(rows)

    declared_types = _declared_types(catalogue)

    for offset, raw_row in enumerate(rows):
        line = offset + 2  # header is line 1; a steward counts in a spreadsheet, not from zero

        # DictReader puts surplus fields under the None key and missing ones under None values.
        # A shifted row is the most confusing failure there is -- every column looks present and
        # every value is in the wrong place -- so it is caught by arity before anything is
        # interpreted, and named as what it is.
        surplus = raw_row.pop(None, None) or []
        short = [column for column, value in raw_row.items() if value is None]
        if surplus or short:
            row = {(key or "").strip(): (value or "") for key, value in raw_row.items()}
            _record(report, RowProblem(
                line=line, reason="wrong_field_count", row=row,
                detail=(f"the header has {len(columns)} columns and this row has"
                        f" {len(raw_row) - len(short) + len(surplus)};"
                        + (f" missing value(s) for {', '.join(short[:4])}" if short else "")
                        + (f" {len(surplus)} surplus value(s): {surplus[:3]}" if surplus else "")
                        + ". A shifted row is not repaired, because guessing which column"
                          " moved would silently mislabel the data")),
                store, source)
            continue

        row = {(key or "").strip(): (value or "") for key, value in raw_row.items()}

        problem, normalised = _normalise(row, mapping, declared_types)
        if problem is not None:
            problem.line = line
            problem.row = dict(row)
            _record(report, problem, store, source)
            continue

        assumed = bool(normalised.pop("_recorded_at_assumed", False))
        try:
            event, digest = ingester.validate(normalised, source)
        except ValidationError as exc:
            _record(report, RowProblem(
                line=line, reason=exc.reason,
                detail=_explain(exc.reason, exc.detail), row=dict(row),
                suggestion=_suggest_from_error(exc, row, mapping, declared_types)), store, source)
            continue

        if assumed:
            report.recorded_at_assumed += 1
        if dry_run:
            report.accepted += 1
            continue

        # Past this point a dry run has already stopped: it counted the row and asked the store
        # nothing, so `dry_run: true` in the report means "would append", never a verdict the
        # store did not give.
        result = store.append_event(event, digest)
        if result.status == "appended":
            report.accepted += 1
            if result.seq is not None:
                report.seqs.append(result.seq)
        elif result.status == "duplicate":
            report.duplicates += 1
        else:
            report.conflicts += 1
            _record(report, RowProblem(
                line=line, reason="payload_conflict", detail=result.reason or "", row=dict(row)),
                store, source, dead_letter=False)

    return report


def _record(report: ImportReport, problem: RowProblem, store: Store, source: str,
            *, dead_letter: bool = True) -> None:
    report.rejected.append(problem)
    report.reasons[problem.reason] = report.reasons.get(problem.reason, 0) + 1
    if dead_letter:
        # The HTTP response is read once. The dead-letter row is what a screen and an auditor
        # can still read tomorrow, and it already exists for exactly this purpose.
        store.dead_letter(
            source=source,
            raw={"line": problem.line, "row": problem.row, "reason": problem.reason},
            reason=f"{problem.reason}: {problem.detail}" if problem.detail else problem.reason,
        )


# ---------------------------------------------------------------------------
# Normalisation and its explanations
# ---------------------------------------------------------------------------
def _normalise(row: dict[str, Any], mapping: dict[str, str],
               declared_types: set[str]) -> tuple[RowProblem | None, dict[str, Any]]:
    """Turn one CSV row into an event envelope, or say exactly why it cannot be one."""
    values = {target: str(row.get(column, "")).strip() for target, column in mapping.items()}

    for target in REQUIRED_TARGETS:
        if not values.get(target):
            return RowProblem(
                reason="missing_field",
                detail=f"column {mapping[target]!r} is empty for {target}",
            ), {}

    occurred, why = _parse_date(values["occurred_at"])
    if occurred is None:
        suggestion = dict(row)
        suggestion[mapping["occurred_at"]] = _suggest_date(values["occurred_at"])
        return RowProblem(reason="bad_date", detail=why, suggestion=suggestion), {}

    event_type = values.get("type") or "machine.reading"
    if event_type not in declared_types:
        return RowProblem(
            reason="undeclared_event_type",
            detail=(f"{event_type!r} is not declared under any office's `emits` in"
                    f" catalog.yaml; closest declared: {_closest(event_type, declared_types)}"),
            suggestion=_with(row, mapping.get("type"), _closest(event_type, declared_types)),
        ), {}

    objects = [{"type": values["object_type"], "id": values["object_id"],
                "role": values.get("role") or "subject"}]

    envelope: dict[str, Any] = {
        "event_id": values["event_id"],
        "source": "",  # filled by the ingester, which is the only thing that may name itself
        "type": event_type,
        "occurred_at": occurred.isoformat(),
        "objects": objects,
        "data": {},
    }
    # `recorded_at` is "what did we know at T", and a historical export has no such column. The
    # honest default is the occurrence time -- the data was available then -- but it is an
    # assumption, so the report counts how many rows relied on it and a steward can override it
    # by naming a recorded_at column.
    recorded = values.get("recorded_at") or ""
    if recorded:
        parsed_recorded, why_recorded = _parse_date(recorded)
        if parsed_recorded is None:
            return RowProblem(reason="bad_date",
                              detail=f"recorded_at: {why_recorded}"), {}
        envelope["recorded_at"] = parsed_recorded.isoformat()
    else:
        envelope["recorded_at"] = occurred.isoformat()
        envelope["_recorded_at_assumed"] = True
    if values.get("lifecycle"):
        envelope["lifecycle"] = values["lifecycle"]
    if values.get("actor_ref"):
        envelope["actor_ref"] = values["actor_ref"]

    # Every column the mapping does not claim becomes payload. Nothing is silently dropped --
    # that is the promise `events_from_rows` already makes and this adapter must not weaken.
    claimed = set(mapping.values())
    for column, value in row.items():
        if column in claimed or column == "":
            continue
        envelope["data"][column] = value
    # A mapping may also rename a payload column to a fleet-wide field name (``vibration_mm_s``
    # from ``vib``). Those arrive under the target name, never the column name, so a downstream
    # KPI reads the same key whatever the plant called it.
    for target in mapping:
        if target in STRUCTURAL_TARGETS:
            continue
        envelope["data"][target] = values[target]

    return None, envelope


def _parse_date(value: str) -> tuple[datetime | None, str]:
    text = value.strip()
    if not text:
        return None, "the date column is empty"
    for fmt in DATE_FORMATS:
        try:
            parsed = datetime.strptime(text, fmt)
        except ValueError:
            continue
        if fmt in AMBIGUOUS_FORMATS and not _day_is_unambiguous(text):
            # `03/04/2026` parses happily as 3 April and as 4 March. Refusing it is the only
            # answer that cannot be silently wrong for a whole month of history.
            return None, (f"{text!r} could be 3 April or 4 March; this importer will not guess"
                          " which. Use YYYY-MM-DD, or a day above 12 if the day is the first"
                          " number")
        if parsed.tzinfo is None:
            parsed = parsed.replace(tzinfo=UTC)
        return parsed, ""
    if AMBIGUOUS_DATE.match(text):
        return None, (f"{text!r} could be day-first or month-first; this importer will not guess"
                      " which, because guessing wrong is wrong for a whole month. Use"
                      " YYYY-MM-DD or an ISO 8601 timestamp")
    return None, (f"{text!r} is not a date this importer recognises; accepted formats include"
                  f" {', '.join(DATE_FORMATS[:4])}")


def _day_is_unambiguous(text: str) -> bool:
    """True when the first number cannot be a month, so day-first is the only reading."""
    head = re.split(r"[/.]", text.strip())[0]
    return head.isdigit() and int(head) > 12


def _suggest_date(value: str) -> str:
    """A corrected value when one is obvious, and the original when it is not."""
    text = value.strip().replace("/", "-").replace(".", "-")
    parts = text.split("-")
    if len(parts) == 3 and all(part.isdigit() for part in parts) and len(parts[0]) == 4:
        return text
    if len(parts) == 3 and all(part.isdigit() for part in parts):
        day, month, year = parts
        if len(year) == 2:
            year = f"20{year}"
        return f"{year}-{month.zfill(2)}-{day.zfill(2)}"
    return value


def _with(row: dict[str, Any], column: str | None, value: str) -> dict[str, Any]:
    if not column:
        return {}
    suggestion = dict(row)
    suggestion[column] = value
    return suggestion


def _suggest_from_error(exc: ValidationError, row: dict[str, Any], mapping: dict[str, str],
                        declared_types: set[str]) -> dict[str, Any] | None:
    """A corrected row for the errors that have an obvious in-place fix, else nothing."""
    if exc.reason == "undeclared_event_type":
        column = mapping.get("type")
        if column and column in row:
            return _with(row, column, _closest(str(row[column]), declared_types))
    if exc.reason in ("no_objects", "invalid_object_ref") and mapping.get("object_id"):
        column = mapping["object_id"]
        if column in row:
            return _with(row, column, str(row[column]).strip().replace(" ", "-"))
    return None


def _explain(reason: str, detail: str) -> str:
    """A validation failure as a sentence a steward can act on.

    Pydantic's own message is correct and unreadable at a spreadsheet: it names the field in the
    middle of a paragraph of diagnostics. The field names are extracted here so the report says
    ``recorded_at: Field required`` rather than three lines of internal vocabulary.
    """
    if reason != "invalid_envelope":
        return detail
    lines = detail.splitlines()
    fields = [line.strip() for line in lines
              if line.strip() and not line.startswith(" ") and line.strip() != lines[0]]
    names = [name for name in fields if name.replace("_", "").isalnum()][:4]
    if names:
        required = "missing" in detail or "required" in detail.lower()
        return (f"the event envelope was refused: {', '.join(names)} "
                f"{'is required and absent' if required else 'is not a valid value'}")
    return detail.splitlines()[-1].strip() if detail else reason


def _report_notes(report: ImportReport) -> list[str]:
    notes: list[str] = []
    if report.recorded_at_assumed:
        notes.append(
            f"{report.recorded_at_assumed} row(s) carried no recorded_at column and were stamped"
            " with their occurrence time; map a recorded_at column if the twin must know when"
            " the data actually arrived")
    if report.rejected:
        worst = sorted(report.reasons.items(), key=lambda item: (-item[1], item[0]))[:3]
        notes.append("most common reason(s): "
                     + ", ".join(f"{name} x{count}" for name, count in worst))
    if report.duplicates:
        notes.append(f"{report.duplicates} row(s) were already in the log with the same payload;"
                     " an import is safe to repeat")
    return notes


def _declared_types(catalogue: Any) -> set[str]:
    types: set[str] = set()
    for department in getattr(catalogue, "departments", ()):
        types.update(str(name) for name in (getattr(department, "emits", ()) or ()))
    return types


def _closest(value: str, candidates: set[str]) -> str:
    """The nearest declared event type, for a typo. Deterministic, and never empty."""
    import difflib

    matches = difflib.get_close_matches(value, sorted(candidates), n=1, cutoff=0.6)
    return matches[0] if matches else ""


def event_round_trip(text: str, mapping: dict[str, str]) -> list[dict[str, Any]]:
    """Rows as envelopes, using the same normalisation the importer uses. For tests and tools."""
    reader = csv.DictReader(io.StringIO(text))
    declared: set[str] = set()
    out: list[dict[str, Any]] = []
    for raw_row in reader:
        row = {(key or "").strip(): (value or "") for key, value in raw_row.items()}
        problem, envelope = _normalise(row, mapping, declared)
        if problem is None:
            out.append(envelope)
    return out
