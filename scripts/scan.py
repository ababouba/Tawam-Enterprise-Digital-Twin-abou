"""The two scans a reviewer runs before trusting a checkout: licence and secrets.

SPDX-License-Identifier: Apache-2.0

SPEC.md F-003 accepts CI when "a planted GPL dependency fails CI". This script is the half
of that promise a person can run locally. It reads the declared project dependency graph from
``pyproject.toml`` and installed ``importlib.metadata`` records, using ``packaging`` to evaluate
PEP 508 markers, then walks the working tree for committed text files. It needs no network and
no remote licence database.

Two rules, in the order they matter:

*Licence.* Tawam is Apache-2.0. The scan starts at the dependencies declared in
``pyproject.toml`` (including optional extras), follows active PEP 508 dependency markers and
their installed transitive requirements, and does not audit unrelated packages on the runner.
Strong copyleft fails the gate. Weak or mixed licences are warnings for maintainer review.

*Secrets.*  A twin of a company is exactly the kind of repository that accumulates a real
connection string or a provider key in a fixture. High-confidence patterns (provider key
prefixes, private-key blocks) fail the scan. Passwords embedded in a URL are warnings: the
repository legitimately documents ``postgresql://user:pass@host/db`` and a throwaway
development password, and a scan that cannot tell documentation from a credential is a scan
people turn off.

    python scripts/scan.py                 # both scans, exit 1 on a failure
    python scripts/scan.py --licences      # only the licence scan
    python scripts/scan.py --secrets      # only the secret scan
"""

from __future__ import annotations

import argparse
import importlib.metadata as metadata
import re
import tomllib
from dataclasses import dataclass, field
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]

#: Licences that would relicense the deliverable if they were linked into it.
STRONG_COPYLEFT = (
    "GPL-2.0", "GPL-3.0", "GPLV2", "GPLV3", "AGPL", "SSPL", "CPAL", "EUPL",
    "OSL-3.0", "CC-BY-SA",
)
#: Copyleft that constrains a file rather than the whole work; a person must sign these off.
#: Bare ``MPL`` matters: the common classifier spells it "Mozilla Public License 2.0 (MPL 2.0)",
#: with no hyphen, so a pattern keyed on ``MPL-2`` would miss the most likely offender.
WEAK_COPYLEFT = ("LGPL", "MPL", "EPL", "CDDL")
#: Does the licence permit use inside an Apache-2.0 product without further work?
PERMISSIVE = (
    "MIT", "BSD", "APACHE", "ISC", "PSF", "PYTHON", "UNLICENSE", "0BSD", "ZLIB",
    "BSL-1.0", "CC0",
)

SECRET_PATTERNS: tuple[tuple[str, str, bool], ...] = (
    # (name, regular expression, fatal?)
    ("private key block", r"-----BEGIN (?:RSA |EC |OPENSSH |PGP )?PRIVATE KEY-----", True),
    ("AWS access key", r"\bAKIA[0-9A-Z]{16}\b", True),
    ("GitHub token", r"\bghp_[A-Za-z0-9]{30,}\b|\bgithub_pat_[A-Za-z0-9_]{40,}\b", True),
    ("Slack token", r"\bxox[baprs]-[A-Za-z0-9-]{10,}\b", True),
    ("OpenAI-style key", r"\bsk-(?:live|test|proj|ant)-[A-Za-z0-9_-]{16,}\b", True),
    ("Google API key", r"\bAIza[0-9A-Za-z_-]{30,}\b", True),
    ("Anthropic key", r"\bsk-ant-[A-Za-z0-9_-]{20,}\b", True),
    # A password in a URL: usually documentation, sometimes a real credential.
    ("password in a URL", r"\b[a-z][a-z0-9+.-]*://[^\s:/@\"']+:[^\s:/@\"']{3,}@", False),
)

#: Files whose contents are not text we can read meaningfully, or are not worth scanning.
SKIP_DIRS = {
    ".git", "node_modules", "__pycache__", ".venv", "venv", ".hypothesis", ".pytest_cache",
    ".ruff_cache", "dist", "build", "out", "target", ".mypy_cache", ".arena",
}
#: Binary suffixes; a private key in a PNG is not a thing, and reading 300 MB of wheels is not
#: a thing either.
SKIP_SUFFIXES = {
    ".png", ".jpg", ".jpeg", ".gif", ".webp", ".ico", ".pdf", ".zip", ".gz", ".whl",
    ".so", ".dylib", ".dll", ".pyc", ".db", ".sqlite", ".wal", ".shm",
}
MAX_BYTES = 2_000_000


@dataclass
class Finding:
    verdict: str  # "fail" | "warn"
    subject: str
    detail: str
    where: str = ""


@dataclass
class Report:
    findings: list[Finding] = field(default_factory=list)
    checked: int = 0

    def add(self, verdict: str, subject: str, detail: str, where: str = "") -> None:
        self.findings.append(Finding(verdict, subject, detail, where))

    @property
    def failures(self) -> list[Finding]:
        return [f for f in self.findings if f.verdict == "fail"]

    @property
    def warnings(self) -> list[Finding]:
        return [f for f in self.findings if f.verdict == "warn"]

    @property
    def ok(self) -> bool:
        return not self.failures


def _normalise(text: str) -> str:
    """``Apache License, Version 2.0`` and ``Apache-2.0`` must compare equal."""
    text = text.upper()
    text = re.sub(r"[^A-Z0-9.]+", "-", text).strip("-")
    return text


#: Permissiveness order. A choice takes the best branch, a conjunction the strictest term.
_RANK = {"permissive": 0, "weak": 1, "unknown": 2, "strong": 3}


def _classify_term(term: str) -> str:
    """Classify one licence id.

    Order matters here: ``LGPL`` contains ``GPL``, and ``AGPL`` contains both.
    """
    upper = term.upper()
    if any(bad in upper for bad in ("AGPL", "AFFERO", "SSPL", "CPAL", "EUPL", "OSL-3.0",
                                    "CC-BY-SA")):
        return "strong"
    if "LGPL" in upper or any(weak in upper for weak in WEAK_COPYLEFT):
        # Weak copyleft: the constraint reaches the modified files, not the whole product.
        return "weak"
    if re.search(r"(?<!L)GPL", upper):
        return "strong"
    if any(perm in upper for perm in PERMISSIVE):
        return "permissive"
    return "unknown"


#: ``(` `)` `AND` `OR` as words, or one licence id (which may contain ``-``, ``.`` and ``+``).
_TOKEN = re.compile(r"\(|\)|\bAND\b|\bOR\b|\bWITH\b|[A-Za-z0-9][A-Za-z0-9.+-]*", re.IGNORECASE)


def _tokens(expression: str) -> list[str]:
    """Tokenise an SPDX expression without starving it of parentheses.

    The expression is *not* normalised first: normalising turns spaces into hyphens, which
    would glue ``AND`` onto the licence id beside it and make ``MPL-2.0 AND (Apache-2.0 OR
    MIT)`` read as a single permissive-looking term.
    """
    return [token.upper() if token.lower() in {"and", "or", "with"} else token
            for token in _TOKEN.findall(expression)]


class _Parser:
    """Recursive descent over ``term (AND|OR term)*`` with parentheses; AND binds tighter."""

    def __init__(self, tokens: list[str]) -> None:
        self.tokens = tokens
        self.at = 0

    def peek(self) -> str:
        return self.tokens[self.at] if self.at < len(self.tokens) else ""

    def take(self) -> str:
        part = self.peek()
        self.at += 1
        return part

    def parse(self) -> str:
        return self.expression()

    def expression(self) -> str:
        rating = self.conjunction()
        while self.peek() == "OR":
            self.take()
            other = self.conjunction()
            # Either branch may be taken, so the most permissive one decides.
            rating = min(rating, other, key=lambda r: _RANK[r])
        return rating

    def conjunction(self) -> str:
        rating = self.atom()
        while self.peek() == "AND":
            self.take()
            other = self.atom()
            # Every term applies, so the strictest one decides.
            rating = max(rating, other, key=lambda r: _RANK[r])
        return rating

    def atom(self) -> str:
        part = self.take()
        if part == "(":
            rating = self.expression()
            if self.peek() == ")":
                self.take()
            return rating
        if part in {"", ")", "AND", "OR", "WITH"}:
            # A malformed expression is not a permissive one.
            return "unknown"
        if part in {"UNKNOWN", "NONE", "NOASSERTION"}:
            return "unknown"
        return _classify_term(part)


def _is_plain_name(expression: str) -> bool:
    """True when the statement is a licence *name*, not a boolean expression.

    Metadata is written both ways: ``MIT AND PSF-2.0`` is an expression, while
    ``GNU General Public License v3 (GPLv3)`` is a name with no operators at all. Tokenising
    the second one yields "GNU", "General", "Public", ... and the first token alone would be
    reported as unknown -- which is how a planted GPL dependency slipped through the first
    draft of this file, and why this predicate exists rather than a cleverer regex.
    """
    return not re.search(r"\b(AND|OR)\b", expression, re.IGNORECASE)


def classify(expression: str) -> str:
    """Sort a licence expression into ``permissive``, ``weak``, ``strong`` or ``unknown``.

    A choice (``MIT OR Apache-2.0``) is only as restrictive as its best branch, because the
    integrator may take that branch; a conjunction (``AND``) is as restrictive as its worst
    term. Parentheses matter: ``MPL-2.0 AND (Apache-2.0 OR MIT)`` applies MPL-2.0 whatever
    else is chosen, so it is weak copyleft, not permissive. Anything unparseable is
    ``unknown``, which the caller reports as a warning -- a gate that guesses in the
    permissive direction is worse than no gate.
    """
    if not _normalise(expression):
        return "unknown"
    if _is_plain_name(expression):
        # Parentheses in a prose name are an abbreviation, not grouping: "(GPLv3)".
        return _classify_term(re.sub(r"[()]", " ", expression))
    return _Parser(_tokens(expression)).parse()


def _licence_candidates(dist: metadata.Distribution) -> list[str]:
    """Every place a package may state its licence, most machine-readable first.

    The order matters because packages disagree with themselves. ``certifi`` carries
    ``License: MPL-2.0`` and a classifier that spells the same licence out in prose; reading
    the prose first would report an unidentified licence for a package whose licence is
    perfectly legible. So all the statements are collected and the first one that classifies
    as *anything but unknown* wins.
    """
    candidates: list[str] = []
    expression = (dist.metadata.get("License-Expression") or "").strip()
    if expression:
        candidates.append(expression)
    licence = (dist.metadata.get("License") or "").strip()
    if licence:
        # Some packages paste the whole licence text into this field.
        candidates.append(licence.splitlines()[0].strip()[:80])
    for classifier in (dist.metadata.get_all("Classifier") or []):
        if classifier.startswith("License ::"):
            candidates.append(classifier.split("::")[-1].strip())
    return [c for c in candidates if c]


def _declared_licence(dist: metadata.Distribution) -> str:
    candidates = _licence_candidates(dist)
    for candidate in candidates:
        if classify(candidate) != "unknown":
            return candidate
    return candidates[0] if candidates else ""


def _distribution_key(name: str) -> str:
    """PEP 503-normalise a distribution name without needing a package manager."""
    return re.sub(r"[-_.]+", "-", name).lower()


def _selected_requirements(
    specifications: list[tuple[str, str]],
) -> list[tuple[str, tuple[str, ...]]]:
    """Parse requirements and apply PEP 508 markers for the selected project extra."""
    from packaging.markers import default_environment
    from packaging.requirements import Requirement

    selected: list[tuple[str, tuple[str, ...]]] = []
    for specification, extra in specifications:
        requirement = Requirement(specification)
        environment = default_environment()
        environment["extra"] = extra
        if requirement.marker is not None and not requirement.marker.evaluate(environment):
            continue
        selected.append((_distribution_key(requirement.name), tuple(requirement.extras)))
    return selected


def _declared_project_dependencies() -> list[tuple[str, tuple[str, ...]]]:
    """Read runtime and every published optional extra from pyproject.toml."""
    project_file = ROOT / "pyproject.toml"
    data = tomllib.loads(project_file.read_text(encoding="utf-8"))
    project = data.get("project", {})
    specifications = [(line, "") for line in project.get("dependencies", [])]
    for extra, requirements in project.get("optional-dependencies", {}).items():
        specifications.extend((line, extra) for line in requirements)
    return _selected_requirements(specifications)


def _project_distribution_closure(
    installed: list[metadata.Distribution],
) -> tuple[list[metadata.Distribution], list[str]]:
    """Resolve the project's declared distribution closure from installed metadata.

    This deliberately does not audit every package preinstalled on a developer machine or CI
    runner. It starts at pyproject.toml (including all published extras) and follows each
    selected package's Requires-Dist metadata, evaluating markers for the current Python,
    platform, and explicitly requested extras.
    """
    by_name = {
        _distribution_key((dist.metadata.get("Name") or "").strip()): dist
        for dist in installed
        if (dist.metadata.get("Name") or "").strip()
    }
    direct = _declared_project_dependencies()
    direct_names = {name for name, _ in direct}
    missing_direct: list[str] = []
    selected: dict[str, metadata.Distribution] = {}
    processed_extras: dict[str, set[str]] = {}
    pending = list(direct)

    while pending:
        name, requested_extras = pending.pop()
        key = _distribution_key(name)
        dist = by_name.get(key)
        if dist is None:
            if key in direct_names:
                missing_direct.append(key)
            continue
        selected[key] = dist
        extras_to_process = set(requested_extras) or {""}
        already_processed = processed_extras.setdefault(key, set())
        new_extras = extras_to_process - already_processed
        if not new_extras:
            continue
        already_processed.update(new_extras)
        from packaging.markers import default_environment
        from packaging.requirements import Requirement

        for specification in getattr(dist, "requires", None) or []:
            requirement = Requirement(specification)
            for extra in new_extras:
                environment = default_environment()
                environment["extra"] = extra
                if requirement.marker is not None and not requirement.marker.evaluate(environment):
                    continue
                pending.append((
                    _distribution_key(requirement.name), tuple(requirement.extras),
                ))

    return list(selected.values()), sorted(set(missing_direct))


def scan_licences(dists: list[metadata.Distribution] | None = None) -> Report:
    report = Report()
    if dists is None:
        dists, missing = _project_distribution_closure(list(metadata.distributions()))
        for name in missing:
            report.add(
                "warn", name, "declared project dependency is not installed",
                "install the relevant project extra before release verification",
            )
    for dist in dists:
        name = (dist.metadata.get("Name") or "").strip()
        if not name:
            continue
        report.checked += 1
        declared = _declared_licence(dist)
        verdict = classify(declared)
        version = getattr(dist, "version", "")
        subject = f"{name} {version}".strip()
        if verdict == "strong":
            report.add("fail", subject, f"strong copyleft licence ({declared})",
                       "licence would apply to the whole work")
        elif verdict == "weak":
            report.add("warn", subject, f"weak copyleft or mixed licence ({declared})",
                       "a person must confirm this is acceptable")
        elif verdict == "unknown":
            report.add("warn", subject, "no machine-readable licence declared",
                       "check the project's own licence before relying on it")
    return report


def scan_secrets(root: Path = ROOT) -> Report:
    report = Report()
    compiled = [(name, re.compile(pattern), fatal) for name, pattern, fatal in SECRET_PATTERNS]
    for path in _walk(root):
        try:
            if path.stat().st_size > MAX_BYTES:
                continue
            text = path.read_text(encoding="utf-8", errors="ignore")
        except OSError:
            continue
        report.checked += 1
        try:
            relative = path.relative_to(root)
        except ValueError:
            relative = path
        for number, line in enumerate(text.splitlines(), start=1):
            for name, pattern, fatal in compiled:
                if pattern.search(line):
                    report.add(
                        "fail" if fatal else "warn",
                        name,
                        "found in a committed file",
                        f"{relative}:{number}",
                    )
    return report


def _walk(root: Path):
    for path in sorted(root.rglob("*")):
        parts = set(path.parts)
        if parts & SKIP_DIRS or any(part.endswith(".egg-info") for part in parts):
            continue
        if path.is_dir() or path.suffix.lower() in SKIP_SUFFIXES:
            continue
        yield path


def _print(title: str, report: Report, unit: str) -> None:
    print(f"{title}: {report.checked} {unit} checked")
    for finding in report.failures:
        print(f"  FAIL {finding.subject} :: {finding.detail} :: {finding.where}")
    for finding in report.warnings:
        print(f"  warn {finding.subject} :: {finding.detail} :: {finding.where}")
    if report.ok and not report.warnings:
        print("  clean")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Licence and secret scans for WIP gating.")
    parser.add_argument("--licences", action="store_true", help="only the licence scan")
    parser.add_argument("--secrets", action="store_true", help="only the secret scan")
    parser.add_argument("--root", default=str(ROOT), help="tree to scan for secrets")
    args = parser.parse_args(argv)
    both = not (args.licences or args.secrets)

    ok = True
    if both or args.licences:
        report = scan_licences()
        _print("licences", report, "distributions")
        ok = ok and report.ok
    if both or args.secrets:
        report = scan_secrets(Path(args.root))
        _print("secrets", report, "files")
        ok = ok and report.ok
    print("scan passed" if ok else "scan FAILED")
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
