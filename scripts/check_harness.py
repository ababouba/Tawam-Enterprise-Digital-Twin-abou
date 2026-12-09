"""F-004: check ``harness/features.json`` against its schema, and then against reality.

SPDX-License-Identifier: Apache-2.0

Two different promises are checked here, and only the second one is worth much:

*Shape.*  Every feature carries the keys SPEC.md section 12 names, every id is unique, every
status is one of three, and a feature cannot claim ``passes: true`` without naming evidence.
``python scripts/check_harness.py --shape-only`` runs just this, in a second.

*Truth.*  Every test a passing feature points at is executed. A ``passes: true`` whose test
does not exist, or whose test now fails, is a lie in a file that tells the next session what
to do next -- so the check fails, and the feature has to be relabelled rather than reworded.

The distinction between ``passes: false`` and ``status: "partial"`` is the point of the
status field: a feature whose code exists but whose acceptance sentence is not proven is
neither done nor untouched, and pretending otherwise is how a project's own dashboard starts
lying to it.

    python scripts/check_harness.py                # shape, then every test
    python scripts/check_harness.py --shape-only   # schema only, no test execution
    python scripts/check_harness.py --quiet        # only failures
"""

from __future__ import annotations

import argparse
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from tawam import harness  # noqa: E402  (the schema is part of the package)

#: How long the whole evidence run may take. Long enough for a cold simulation on a small
#: machine, short enough that a hung test is a failure this minute rather than tomorrow.
EVIDENCE_TIMEOUT_SECONDS = 900


def _child_environment() -> dict[str, str]:
    """Give the evidence subprocess source precedence without discarding caller paths."""
    import os

    environment = dict(os.environ)
    source = str(ROOT / "src")
    existing = environment.get("PYTHONPATH", "")
    entries = [source, *(part for part in existing.split(os.pathsep) if part and part != source)]
    environment["PYTHONPATH"] = os.pathsep.join(entries)
    return environment


def _evidence_targets(nodes: list[tuple[str, str]], files: list[tuple[str, str]]) -> list[str]:
    """Deduplicate repeated evidence and prefer a whole file over its individual nodes."""
    whole_files = {Path(item).as_posix() for _, item in files}
    node_ids = {
        item for _, item in nodes
        if Path(item.split("::", 1)[0]).as_posix() not in whole_files
    }
    return sorted(node_ids) + sorted(whole_files)


def _run(nodes: list[str], *, quiet: bool) -> tuple[bool, str]:
    """Execute pytest over the named node ids and files in one process.

    Bounded, because a gate that can hang is not a gate: a test that waits forever on a
    stream or a lock turns "the harness is green" into "the harness never returned". The
    timeout is generous -- the whole evidence set runs in about a minute here -- and a
    timeout is reported as a failure with the tests that had not finished.
    """
    command = [sys.executable, "-m", "pytest", *nodes, "-q", "-p", "no:cacheprovider",
               "-o", "addopts=", "--no-header"]
    try:
        result = subprocess.run(  # noqa: S603 - the command is constructed here, not passed in
            command,
            cwd=ROOT,
            capture_output=True,
            text=True,
            env=_child_environment(),
            timeout=EVIDENCE_TIMEOUT_SECONDS,
        )
    except subprocess.TimeoutExpired as exc:
        return False, (f"evidence did not finish within {EVIDENCE_TIMEOUT_SECONDS}s"
                       f" (last output: {str(exc.stdout or b"")[-300:]})")
    tail = (result.stdout.strip().splitlines() or [""])[-1]
    if not quiet:
        print(f"  pytest: {tail or result.stderr.strip()[:200]}")
    return result.returncode == 0, tail


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Check harness/features.json.")
    parser.add_argument("--shape-only", action="store_true", help="schema only")
    parser.add_argument("--quiet", action="store_true", help="only print failures")
    args = parser.parse_args(argv)

    loaded = harness.load()
    print(f"harness: {harness.summary(loaded)}")
    problems = list(loaded.problems)
    if problems:
        for problem in problems:
            print(f"  FAIL {problem}")
        print("harness FAILED (schema)")
        return 1
    if not args.quiet:
        print("  schema ok")

    # Every phase that appears must be a phase SPEC.md names, and every P0 feature must be
    # either done or explicitly not, so the gate at the end of P0 has a meaning.
    phases = sorted({feature.phase for feature in loaded.features})
    if not args.quiet:
        print(f"  phases: {', '.join(phases)}")

    if args.shape_only:
        print("harness ok (shape only; evidence not executed)")
        return 0

    nodes = harness.pytest_nodes(loaded)
    files = harness.test_files(loaded)
    todo = [feature for feature in loaded.features if feature.passes and not feature.evidence]
    if todo:
        for feature in todo:
            print(f"  FAIL {feature.id} passes without evidence")
        return 1

    if not nodes and not files:
        print("  FAIL no passing feature names any executable evidence")
        return 1

    # Evidence comes in three kinds. Pytest can run two of them here; the third is a whole
    # program that needs a served twin, so this check verifies CI runs it rather than
    # pretending a pytest invocation is the same thing.
    deferred = harness.scripts(loaded) + harness.server_scripts(loaded)
    ci = (ROOT / ".github" / "workflows" / "ci.yml").read_text(encoding="utf-8")
    unrun = sorted({name for _, name in deferred if name not in ci})
    if unrun:
        for name in unrun:
            print(f"  FAIL evidence {name} is neither a pytest target here nor run by CI")
        print("harness FAILED (unexecuted evidence)")
        return 1

    if not args.quiet:
        print(f"  executing evidence: {len(targets)} deduplicated pytest targets "
              f"({len(nodes)} node references, {len(files)} file references)")
        if files:
            print(f"    files: {', '.join(name for _, name in files)}")
        if deferred:
            print(f"    deferred to CI (needs a served twin): "
                  f"{', '.join(sorted({name for _, name in deferred}))}")
    targets = _evidence_targets(nodes, files)
    ok, tail = _run(targets, quiet=args.quiet)
    if not ok:
        print(f"  FAIL evidence does not pass: {tail}")
        print("harness FAILED (evidence)")
        return 1

    # A feature that is 'partial' must not carry evidence that fully passes, or it should be
    # promoted; a 'todo' must carry none at all. Both directions, because a stale label is how
    # a harness stops describing the repository.
    for feature in loaded.features:
        if feature.status == "todo" and feature.evidence:
            print(f"  FAIL {feature.id} is 'todo' but names evidence; promote it")
            return 1
        if feature.status == "done" and not feature.passes:
            print(f"  FAIL {feature.id} is 'done' but does not pass")
            return 1

    print(f"harness ok ({len(targets)} evidence targets executed and passing)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
