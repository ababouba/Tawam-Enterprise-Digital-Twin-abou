# Contributing to Tawam

SPDX-License-Identifier: Apache-2.0

## From a fresh clone to green

SPEC.md's P0 gate is "fresh clone to green in one documented command sequence". This is that
sequence. It needs Python 3.12+ and Node 20 for the parser check; nothing else.

```bash
git clone <url> tawam && cd tawam
python -m venv .venv && . .venv/bin/activate
pip install -e ".[dev]"                  # runtime + test dependencies
python -m pip install playwright           # optional: only for real-browser tests
python -m playwright install chromium    # optional: only for tests/browser/drive.py
PYTHONPATH=src pytest tests -q           # behaviour
ruff check src tests scripts             # lint
node scripts/check-web.mjs               # every browser module parses
python scripts/scan.py                   # licences installed, secrets committed
python scripts/check_harness.py --shape-only   # the delivery checklist is well formed
python scripts/serve.py                  # and then: http://127.0.0.1:8000
```

With Docker, generate local secrets first, then start the stack. `compose.yaml` runs the
migrations, creates the least-privilege role and starts the app once the database is healthy:

```bash
python scripts/generate_secrets.py
docker compose up --build
```

## The four checks

Nothing is merged until all four pass. They are cheap; run them before every push.

```bash
PYTHONPATH=src python -m pytest tests -q   # behaviour
ruff check src tests scripts             # style and correctness lints
node scripts/check-web.mjs                # every browser module parses as a browser parses it
python scripts/scan.py                    # licences actually installed, and secrets committed
```

`scripts/scan.py` is SPEC.md F-003 made runnable. It starts from the runtime and optional
dependencies declared in `pyproject.toml`, follows active PEP 508 markers through installed
transitive package metadata, and does not audit unrelated software on the runner. A strong
copyleft licence fails the build; weak or mixed licences (including MPL) and missing metadata are
review warnings. A planted GPL dependency fails by design -- `tests/unit/test_scan.py` plants
one and asserts the failure. The secret half fails on provider key prefixes and private
key blocks, and warns on passwords embedded in a URL, because the repository documents
`postgresql://user:pass@host/db` on purpose. Run it with `--licences` or `--secrets` for one half
at a time.

Two more checks exist for integration work. Both need a running server (`python scripts/serve.py`)
and both are backend-agnostic, so run them against the demo (SQLite) **and** against a
PostgreSQL URL before claiming a change works:

```bash
python scripts/http_smoke.py --base http://127.0.0.1:8000   # the HTTP surface, in sequence
python tests/browser/serve_check.py --base http://127.0.0.1:8000  # the UI, without a browser
python tests/browser/drive.py --base http://127.0.0.1:8000  # the UI, in a real Chromium
```

- `http_smoke.py` follows one proposal from the inbox through a decision, the outbox and the
  audit chain, then proves the effect cannot be replayed, then runs a scenario and a cycle.
- `serve_check.py` walks every asset the app loads, resolves every named import across the
  module graph, checks that every route has a view and every translated string has three
  languages, and reads the fields the approval view needs from the API. It is the cheap half of
  `drive.py` and the half that runs in CI on every push.
- `drive.py` is the authority on rendering. It needs about 400 s and a machine with memory to
  spare; on a small runner it stalls, which is why CI runs the other two first.

Configuring the tests to use PostgreSQL (`TAWAM_TEST_POSTGRES`) is described in the README; a
change that only passes on SQLite is not finished.

## Rules that are not negotiable

1. **Nothing is claimed before it is run.** A feature is done when a test, a script or a browser
   run proves it. Screenshots and command output are the evidence.
2. **Facts, estimates and projections are never mixed.** A number on a screen must carry its
   origin: an event, a simulation run with its interval, or a belief with its age.
3. **Reasoning is not authorization.** An agent that reasons its way to an action still goes
   through policy, and policy reports to a person when the rule says so.
4. **The event log is append-only.** Corrections are new events. A migration may add a column;
   it may not rewrite history.
5. **The catalogue is the contract.** A new office, goal, plan, event type or permission is a
   change to `catalog.yaml` first; code follows the catalogue, not the other way round.
6. **Tests state behaviour, not implementation.** A test names the decision a person can make or
   the refusal the system must give.

## Adding an office

1. Add the office, its units, objects, emitted and consumed events, KPIs, beliefs, goals and
   plans to `catalog.yaml`.
2. Run `tawam check` (or `python -m tawam.catalog`) to validate the catalogue.
3. Add a projection if the office changes object state.
4. Nothing else: the agent page, the roster and the goal list are catalogue-driven.

## Commit messages

Short imperative subject, then *why*. The body explains the decision, not the diff.
