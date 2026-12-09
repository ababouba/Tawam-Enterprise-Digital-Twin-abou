"""The delivery harness: which features are done, and the evidence that says so.

SPDX-License-Identifier: Apache-2.0

``harness/features.json`` is SPEC.md section 12 as data, and ``harness/progress.md`` is the
log AGENTS.md tells every new session to read first. This module is the schema both are
checked against, in CI and on a laptop, by the same code.

The rule it enforces is the project's own (AGENTS.md): a feature is ``passes: true`` only
when a test that exists, and actually passes, says so. The evidence field is therefore
mandatory for a passing feature -- an unverifiable claim of completion is exactly what this
file exists to prevent -- and ``scripts/check_harness.py`` runs every named test rather than
trusting the name.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[2]
FEATURES_PATH = ROOT / "harness" / "features.json"
PROGRESS_PATH = ROOT / "harness" / "progress.md"

#: The keys SPEC.md section 12 names for every row.
REQUIRED_KEYS = ("id", "phase", "description", "acceptance", "passes")

#: A bare identifier: no spaces, no paths -- so a typo cannot masquerade as evidence.
_ID = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")
#: ``tests/some/test_file.py`` -- the file must exist in the tree.
_FILE = re.compile(r"^tests/[A-Za-z0-9_/]+\.py$")
#: ``pytest`` node id: file, ``::`` class, ``::`` test.
_NODE = re.compile(r"^tests/[A-Za-z0-9_/]+\.py::(?:[A-Za-z0-9_]+::)*[A-Za-z0-9_]+$")
#: An operator script that exits non-zero on failure.
_SCRIPT = re.compile(r"^scripts/[A-Za-z0-9_.-]+\.(?:py|mjs)$")

#: Statuses a feature may carry. ``partial`` is the honest label for "the code is there and
#: this part of the acceptance sentence is not": it is not ``false`` (nothing was done) and
#: it is not ``true`` (the sentence is not met).
STATUSES = ("done", "partial", "todo")
#: "P0 Foundation" through the spec's "P9 to P11", written as a bare range with no title.
PHASE_PATTERN = re.compile(r"^P\d+(?:\s*[–-]\s*P\d+)?(?:\s+\S.*)?$")


@dataclass
class Problem:
    where: str
    message: str

    def __str__(self) -> str:  # pragma: no cover - presentation only
        return f"{self.where}: {self.message}"


@dataclass
class Feature:
    id: str
    phase: str
    description: str
    acceptance: str
    passes: bool
    status: str = "todo"
    evidence: list[str] = field(default_factory=list)
    note: str = ""


@dataclass
class Harness:
    version: str
    source: str
    features: list[Feature]
    problems: list[Problem] = field(default_factory=list)

    @property
    def ok(self) -> bool:
        return not self.problems

    @property
    def passing(self) -> list[Feature]:
        return [f for f in self.features if f.passes]

    def by_id(self, feature_id: str) -> Feature | None:
        return next((f for f in self.features if f.id == feature_id), None)

    def counts(self) -> dict[str, int]:
        counts = {"features": len(self.features), "passing": len(self.passing)}
        for status in STATUSES:
            counts[status] = len([f for f in self.features if f.status == status])
        return counts


def load(path: Path | None = None) -> Harness:
    """Read and validate ``features.json``. Never raises for bad content: it reports."""
    target = Path(path) if path is not None else FEATURES_PATH
    raw = json.loads(target.read_text(encoding="utf-8"))
    return parse(raw)


def parse(raw: dict[str, Any]) -> Harness:
    problems: list[Problem] = []
    features: list[Feature] = []

    if not isinstance(raw, dict):
        return Harness("", "", [], [Problem("features.json", "top level must be an object")])
    version = str(raw.get("version", ""))
    source = str(raw.get("source", ""))
    if not version:
        problems.append(Problem("version", "missing"))
    rows = raw.get("features")
    if not isinstance(rows, list) or not rows:
        return Harness(version, source, [], [*problems,
                                             Problem("features", "must be a non-empty list")])

    seen: set[str] = set()
    for index, row in enumerate(rows):
        where = f"features[{index}]"
        if not isinstance(row, dict):
            problems.append(Problem(where, "must be an object"))
            continue
        missing = [key for key in REQUIRED_KEYS if key not in row]
        if missing:
            problems.append(Problem(where, f"missing keys: {', '.join(missing)}"))
            continue
        feature_id = str(row["id"])
        where = feature_id
        if not re.match(r"^F-\d+$", feature_id):
            problems.append(Problem(where, "id must look like F-123"))
        if feature_id in seen:
            problems.append(Problem(where, "duplicate id"))
        seen.add(feature_id)
        for key in ("phase", "description", "acceptance"):
            if not isinstance(row[key], str) or not row[key].strip():
                problems.append(Problem(where, f"{key} must be a non-empty string"))
        if not isinstance(row["passes"], bool):
            problems.append(Problem(where, "passes must be true or false"))
        status = str(row.get("status", "done" if row["passes"] is True else "todo"))
        if status not in STATUSES:
            problems.append(Problem(where, f"status must be one of {', '.join(STATUSES)}"))
        if status == "done" and row["passes"] is not True:
            problems.append(Problem(where, "status 'done' requires passes: true"))
        if row["passes"] is True and status != "done":
            problems.append(Problem(where, "passes: true requires status 'done'"))
        if PHASE_PATTERN.match(str(row["phase"])) is None:
            problems.append(
                Problem(where, f"phase {row['phase']!r} must look like 'P0 Foundation'"))

        evidence = row.get("evidence", [])
        if not isinstance(evidence, list) or any(not isinstance(e, str) for e in evidence):
            problems.append(Problem(where, "evidence must be a list of strings"))
            evidence = []
        if row["passes"] is True:
            if not evidence:
                problems.append(Problem(
                    where, "passes: true without evidence -- name the test that proves it"))
            for item in evidence:
                problems.extend(_check_evidence(where, item))

        features.append(Feature(
            id=feature_id,
            phase=str(row["phase"]),
            description=str(row["description"]),
            acceptance=str(row["acceptance"]),
            passes=bool(row["passes"]),
            status=status,
            evidence=list(evidence),
            note=str(row.get("note", "")),
        ))

    return Harness(version, source, features, problems)


def _check_evidence(feature_id: str, item: str) -> list[Problem]:
    """One evidence entry: a pytest node, a test file, a script, or a command."""
    problems: list[Problem] = []
    if _NODE.match(item):
        path = item.partition("::")[0]
        if not (ROOT / path).is_file():
            problems.append(
                Problem(feature_id, f"evidence names a file that does not exist: {path}"))
        return problems
    if _FILE.match(item):
        if not (ROOT / item).is_file():
            problems.append(
                Problem(feature_id, f"evidence names a file that does not exist: {item}"))
        return problems
    if _SCRIPT.match(item):
        if not (ROOT / item).is_file():
            problems.append(
                Problem(feature_id, f"evidence names a script that does not exist: {item}"))
        return problems
    if item.endswith((".py", ".mjs")):
        problems.append(Problem(feature_id, f"evidence {item!r} names a file that is not "
                                            "in tests/ or scripts/"))
        return problems
    problems.append(Problem(
        feature_id,
        f"evidence {item!r} is not a pytest node id, a test file or a script -- "
        "a sentence is not evidence",
    ))
    return problems


def pytest_nodes(harness: Harness) -> list[tuple[str, str]]:
    """Every (feature id, node id) a reviewer must actually run."""
    out: list[tuple[str, str]] = []
    for feature in harness.features:
        for item in feature.evidence:
            if _NODE.match(item):
                out.append((feature.id, item))
    return out


def test_files(harness: Harness) -> list[tuple[str, str]]:
    """Evidence pytest can run directly: a node id's file, or a whole test file."""
    out: list[tuple[str, str]] = []
    for feature in harness.features:
        for item in feature.evidence:
            if _FILE.match(item) and not item.startswith("tests/browser/"):
                out.append((feature.id, item))
    return out


def server_scripts(harness: Harness) -> list[tuple[str, str]]:
    """Evidence inside ``tests/browser`` that needs a served twin, so pytest cannot assert it."""
    out: list[tuple[str, str]] = []
    for feature in harness.features:
        for item in feature.evidence:
            if _FILE.match(item) and item.startswith("tests/browser/"):
                out.append((feature.id, item))
    return out


def scripts(harness: Harness) -> list[tuple[str, str]]:
    """Evidence that is a whole program needing a running server, not a pytest node."""
    out: list[tuple[str, str]] = []
    for feature in harness.features:
        for item in feature.evidence:
            if _SCRIPT.match(item):
                out.append((feature.id, item))
    return out


def summary(harness: Harness) -> str:
    counts = harness.counts()
    return (f"{counts['features']} features: {counts['done']} done, "
            f"{counts['partial']} partial, {counts['passing']} passing")
