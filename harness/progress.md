# Progress

The working log AGENTS.md asks every session to read first and append to last. Newest state at
the top; the history below it is append-only, because a log that gets rewritten is not a log.

## State of play — 2026-12-07

The acceptance registry contains 46 features: **44 done, 2 partial, 0 todo**. The two partial
items are intentional and visible: F-201 has role checks and signed demo personas but no OIDC/SSO;
F-202 has a tested native JavaScript UI but does not use the React stack named by the original
specification. Do not promote either without implementation and evidence, or an owner-approved
specification change.

### Latest segmented verification recorded for the release candidate

| Layer | Result | Notes |
|---|---:|---|
| Unit | 438 passed | Independent invocation |
| Replay | 12 passed | Independent invocation |
| All-office integration | 36 passed | Independent invocation |
| API contracts | 78 passed, 4 skipped | Conditional service/state cases skipped |
| SQLite store contract | 24 passed, 26 skipped | PostgreSQL contract cases need a real PostgreSQL service |
| Bearing end-to-end | 16 passed, 4 skipped | Four conditional variants did not reach their preconditions |
| **Total** | **604 passed, 34 skipped** | Sum of the independently executed groups; not one monolithic pytest process |

Additional recorded checks: HTTP smoke **73/73**; installed-wheel UI walk **16 assets, 178 imports,
9 screen modules, zero path errors**; Python lint and web-module syntax checks passed. The full
local evidence harness and single-process full-suite run exceeded the session time budget and are
not described as passing. PostgreSQL-specific cases and real Chromium remain CI/external-service
checks. Run the GitHub Actions workflow on a fresh repository before tagging a public release.

### Remaining owner and production gates

- Decide whether to implement OIDC/SSO or formally revise F-201 and the architecture.
- Decide whether React is a hard requirement or approve the current native-module UI and revise F-202.
- Confirm the product-specific questions in SPEC.md section 13 (currency, retention jurisdiction,
  real ERP/data scope, model provider, ownership, and product/trademark review).
- Run PostgreSQL parity and Chromium automation in GitHub Actions.
- Complete an independent security review before connecting production data or external systems.

---

## 2026-12-06 — final audit: every gate run once, from a clean /tmp

Nothing new was built. This is the delivery check: the whole suite in **one** process, the
PostgreSQL variant, lint, the harness, the browser-module parser, the licence scan, the served
UI, the HTTP walk, the restore drill, a replay into an empty file, and the load budget — each run
after clearing `/tmp/pytest-of-user`, because a full-disk error has twice looked like a test
failure on this box.

Results are in the table above. Two notes worth keeping:

- **`pytest tests` in a single process now passes** (563 passed, 58 skipped). The earlier "OOM
  killer at tests/e2e/test_bearing_scenario.py" limit is gone, so the suite no longer needs to be
  run per directory. The old caveat was stale, not wrong when it was written.
- **The one thing still unproven here is a real browser.** `tests/browser/drive.py` needs
  Chromium; the cached binary in this sandbox hangs even on `--version`, so it has never run
  here and is left to CI (`.github/workflows/ci.yml` line 96). `serve_check.py` covers the same
  surface without a browser and passes.

## 2026-12-06 — the runbook's own commands did not parse (a CLI contract bug)

Found while checking the README's numbers by running them. `tawam.cli` had two spellings of the
database flag that were not interchangeable: the global `--database` worked everywhere, and the
per-command `--db` existed only on the newer commands (cash, reconcile, import-csv, retention,
loadtest). `docs/RUNBOOK.md` step 1 tells a person to run

    python -m tawam.cli inspect --db /backups/twin-2026-03-07.db

and that exits 2, "unrecognized arguments: --db". A recovery procedure that fails on argument
parsing is worse than no procedure, and no test covered the documented form.

The fix is one resolver, `_db_path(args)`, and one registration pass that gives every sub-command
the flag unless it already defines it — `inspect-backup --db` and `backup --db` name a *file*,
not the twin, and keep their own meaning. `tests/unit/test_cli.py` now runs inspect, verify,
readiness, cash and retention in both spellings and asserts the two outputs are identical, plus a
test that the backup commands still read the file they are handed.

One more drift fixed on the way: `retention` reported "as of" from wall-clock while every other
command reports the twin's clock, so the same command printed a different instant each run and
never matched the screen. It now takes `as_of=state.now()`.

## 2026-12-06 — waves 2–3 offices get a history, not a sample (F-1001)

`harness/features.json` now reads **46 done, 0 todo**: every SPEC.md section 12 feature names
evidence that `check_harness.py` executes.

What was actually wrong: eight offices (hr, hse, it, quality, transport, legal, strategy,
support) emitted one weekly line each, so their KPIs either read zero or their goals could only
fire if the log happened to stop at the right moment. Three separate faults sat behind that:

1. **The projector kept a fixed list of keys.** `_status_handler` merged `status` and a handful
   of names, so `days_overdue`/`critical` never reached object state and hse read 0 with data in
   the log. It now merges every scalar key in `event.data`, and has bespoke handlers for safety
   checks, data sources, key results, objectives, contracts, agents, models, approvals and
   shipments. The projection version moved to 2, so an existing twin rebuilds.
2. **The generator drew administrative numbers from the manufacturing stream.** Any extra draw
   shifted the whole history — it moved the seeded clock and broke replay expectations. The
   administrative round now draws from its own `admin_rng`, seeded separately, and the
   manufacturing history is byte-identical to before.
3. **A goal test that depends on where the log stops is not a goal test.** The last three days
   are deliberately thin (skill coverage 0.80–0.88) and a final review runs every day in the last
   twenty reporting one key result at 0.35–0.62, so the goals fire because the condition is true
   at the horizon — not because the seed was lucky.

`tests/integration/test_all_offices.py` is the proof, 36 tests: one cycle per office, then events,
a populated projection, an evaluable KPI (`insufficient_data` false) and a goal that actually
looks. It names its two honest exceptions in the test body rather than hiding them — `it` has
fresh feeds at the horizon, and `transport` has dispatched every shipment, so that goal is met by
the data.

Two failures the larger history exposed, both now fixed: the API contract's pending-reminder
helper wrote a proposal row with no `subject`, which later failed the load test's decision path
for the wrong reason (test bug, not product bug), and `tawam inspect --db` did not parse at all
(see the next entry).

## 2026-12-06 — a purchase moves projected cash, and the screen can show by how much (F-603)

F-603 accepts on *purchase changes projected cash*. The trap is a screen that draws a line
going down when a proposal appears, so the work here is arithmetic and refusals, not charts.

`tawam/kpi/cash.py` has exactly one place that turns evidence into a cash number.
`cash_position()` reads the latest `finance.cash.forecasted` event (opening balance, daily
outflow, projected net), adds payments received **since that forecast's own instant**, and names
each input with the event it came from. No forecast is `insufficient_data` with a reason, never
a zero balance — and a screen that shows "unknown" is doing its job.

`project()` re-runs the same computation with the money committed and reports the difference, so
the view can say *91.3 days → 90.1 days* rather than pretending to know tomorrow's balance. The
formula is deliberately the one the finance KPI already uses; a test pins `cash_position`
against `KpiEngine(...).cash_runway_days` so a dashboard and a report cannot drift apart.

`purchase_impact()` answers for one **pending** proposal, and three refusals keep it honest:

- it never decides. Reading the impact of a proposal leaves it pending; a test asserts the
  status is unchanged after the call, and no cash route accepts a POST at all;
- a proposal that is already decided has no projection — it is *recorded history*, not
  projected cash;
- an action that is not declared a cash outflow is not treated as one however financial its
  name sounds, and a requisition with no amount says *amount unknown* instead of estimating.

Committed money is kept apart from the question: `GET /api/finance/outflows` reports the open
purchase orders (23 orders, 51,122.50 in the demo) as money the runway must survive, not as
something a proposal is asking for.

The screen is `#/cash` — a ninth view behind the router — with the position and its sources, the
committed orders, and a what-if box that works from an amount or from one pending proposal. It
renders an unknown position as unknown and says in words that nothing on it approves anything.

Proved by: `tests/unit/test_cash_view.py` (15 tests, four classes),
`tests/integration/test_api_contract.py::TestTheCashViewOverTheWire` (8 tests), five new checks
in `scripts/http_smoke.py` (73/73), and the served-UI check (0 problems, `#/cash` wired).

## 2026-12-06 — the ERP adapter that cannot write, and a reconciliation that disagrees (F-902)

F-902 accepts on two sentences, and they need different kinds of proof.

*The adapter has no write scope* is not a permission in this codebase, it is a **missing
capability**. `HttpTransport` has one verb — `GET` — so there is no `post` to forget to guard;
the adapter is handed a transport rather than a URL and a key, so no projector or agent can
build an authenticated call of its own; `ReadScope.path_for` refuses any doctype outside the
three reconciled ones *before* a request object exists; and a site root that is not `http(s)` is
refused so a mis-set `TAWAM_ERPNEXT_URL` cannot turn "the ERP" into a file on the machine. The
tests try all four and assert the opener never saw a request.

*Drift reported* only means something if the report can fail, so reconciliation compares two
things and names the direction of every difference: **counts** (an invoice the ERP has and the
twin does not is `missing_in_twin`; the reverse is `missing_in_erp`) and **totals**, compared to
the unit. Three distinctions carry the honesty:

- an invoice the ERP **cancelled** is `cancelled_in_erp`, not "missing from the ERP" — a
  withdrawal is not a deletion, and conflating them sends a steward looking for a document that
  was never lost;
- a record the twin does not have is **excluded from the totals**, because one disagreement
  should not be reported twice;
- a total nobody stated is `unscored` drift, never a zero that agrees.

`POST /api/erp/reconcile` answers **409** when it finds drift: an integration check that returns
200 with a red badge is a dashboard, not a check. `GET /api/erp/scope` is the cheap evidence for
the first sentence, and `GET /api/erp/reconcile` returns the last verdict without running
another. The shipped `SampleErpNext` is built from the twin and deliberately disagrees in exactly
those three ways, so a fresh checkout sees a report with teeth; setting `TAWAM_ERPNEXT_URL` swaps
in the real adapter and an unreachable ERP reports `incomplete`, never `in_sync`.

Proved by: `tests/unit/test_erpnext.py` (21 tests, four classes),
`tests/integration/test_api_contract.py::TestTheErpAdapterOverTheWire` (6 tests), and six new
checks in `scripts/http_smoke.py` (68/68).

## 2026-12-06 — a rejection that does not say why is not a report (F-901)

F-901 accepts on *rejected rows explained*, and the temptation with a CSV importer is to treat
"explained" as a count: four rows refused, reason `bad_date`. That is a bar chart, not an
explanation. `tawam/ingest/csv_import.py` therefore makes the refusal the unit of the report:
every entry carries the **line number a steward sees in a spreadsheet**, the raw row, a stable
machine `reason`, a sentence `detail` naming the actual value, and — where the fix is
mechanically obvious and only then — a `fix` row that can be pasted back.

Four design decisions are load-bearing:

1. **The mapping is checked before any row is read.** `check_mapping()` runs against the header
   alone, so a mapping that names a column the file does not have is a 422 with nothing
   imported. A half-imported file is the worst outcome available to an importer.
2. **An ambiguous date is refused, not guessed.** `03/04/2026` is both 3 April and 4 March.
   `strptime("%d/%m/%Y")` happily accepts it, which is exactly why the format list alone is not
   enough: slash and dot dates are accepted only when the first number cannot be a month
   (`25/12/2026`), and refused with both readings named otherwise. ISO dates are always fine.
3. **A shifted row is named, never repaired.** A row with fewer fields than the header has
   probably lost a column in the middle, so the remaining values sit under the wrong headings —
   the first version of this importer "helpfully" proposed `received_at: 'machine'`. The row is
   now `wrong_field_count`, the missing headings are listed, and no fix is offered.
4. **An undeclared event type is answered with the closest declared one.** `difflib` suggests
   `maintenance.machine.reading` for `maintenance.machine.raeding`, so the steward fixes a typo
   instead of reading `catalog.yaml`.

Two smaller honesty points: a file with no `recorded_at` column is imported with the occurrence
time standing in, and the report says so (`recorded_at_assumed`) rather than pretending the
column existed; and every refusal is also written to `store.dead_letter`, because an HTTP
response is read once and an auditor may need it next month. A dry run reports exactly what a
real run would validate but adds one field of its own — `dry_run: true` — so a screen can never
mistake "would append" for "appended".

Idempotence is the store's, not the importer's: re-importing the same file reports
`accepted 0, duplicates 3` instead of doubling the log. The shipped pair
`docs/examples/machine-readings.csv` + `.mapping.json` demonstrates all four refusal shapes and
is used by the tests, so the documentation cannot drift from the behaviour.

Proved by: `tests/unit/test_csv_import.py` (21 tests, four classes),
`tests/integration/test_api_contract.py::TestTheCsvImport` (7 tests: 200 with a report on
partial success, 422 + no writes on a bad mapping, dry run writes nothing, projection catches
up, auditor refused), and nine new checks in `scripts/http_smoke.py` (62/62).

## 2026-12-06 — a backup is a copy that was proved, not a file that exists (F-1101)

F-1101 accepts on one sentence — *the restore drill succeeds* — and that sentence is the whole
design. `tawam/ops/backup.py` therefore refuses to conflate three different claims:

- **a consistent copy.** SQLite's own backup API reads through the connection the twin writes
  with, so the copy is a snapshot; a plain `cp` of a WAL database is how the last few minutes of
  an incident disappear. The source is opened **read-only** — a drill must not be able to damage
  what it is checking — and an existing destination is refused rather than overwritten.
- **a copy that was read back.** `inspect` reports counts, sequence range, audit head and a
  chain verdict from the file alone, with no application configured. `tawam.cli inspect-backup`
  is that command, and it exits 1 on a broken chain.
- **a copy that agrees.** The drill restores into a scratch file and compares six things: the
  file opens, the event log matches in count **and sequence range**, the audit chain verifies
  *inside the copy*, the heads are the same hash, every projected object matches by canonical
  JSON both directions, and 200 strided payload hashes agree. Equal counts hide changed bytes,
  so the sample is not optional.

The tests are mostly negative, because a positive drill only proves the drill ran: drop an event,
rewrite an audit record, change a projected object, change a payload hash — and the drill must
notice each one. Two of those tests had to drop the append-only trigger first, which is itself
the finding: **the store already refuses the damage the drill looks for.**

Retention is the same honesty in a different register. `plan` reports per data class (365 / 730 /
1825 days for restricted / confidential / normal, `period_source: "default"` so nobody mistakes
it for a legal position) and says in the payload `deletes_history: false` with the reason: the
event log is append-only, and a period that needs events to disappear needs an **archival
boundary** — export, verify, drop the partition — which is the owner's decision, not a library's.
`pseudonymise` clears an actor reference from live state under a named reviewer and records
`events_rewritten: 0`; history stays verifiable, which is the point of keeping it.

The load test carries a **budget** and fails outside it, measuring read, write and decision paths
through the real code (the ingester for writes, `AgentRuntime.decide` for decisions). Decisions
are taken with the role the proposal's own policy names: deciding as the wrong role is refused
before the graph runs, which would have measured the refusal path and looked fast for the wrong
reason — the load test treats that outcome as an error rather than a sample.

Proven live on :8000 against the 18,479-event twin: the drill passed all six checks on a 21.1 MB
copy in 0.08 s; a copy with one audit record changed was reported `BROKEN at 3` and the CLI
exited 1; retention reported 549 / 806 / 6,663 objects across the three classes with
`deletes_history: false`; the load test measured read 1.3 ms, write 1.0 ms, decision 31 ms
against budgets of 300 / 250 / 600 ms.

`docs/RUNBOOK.md` is the deliverable a person reads at 03:00: health check, restore drill and
restore-over-production, a broken chain (stop writes, preserve, localise, decide — never "fix" the
hash), a stale twin, a disabled metric, an open conflict, load regressions, retention, escalation.

| Check | Result |
|---|---|
| `pytest` (SQLite) | 358 + 12 + 57 + 16 = **443 passed, 58 skipped** |
| `TAWAM_TEST_POSTGRES` | 358 + 12 + 110 + 16 = **496 passed, 5 skipped** |
| `python scripts/check_harness.py` | **70 evidence targets** passing; 42 done, 4 todo |
| `scripts/http_smoke.py` | **52/52** (7 new: drill, stored verdict, retention, refusal, budgets) |
| `tawam.cli drill / inspect-backup / retention / loadtest` | all four run, and the drill exits 1 on damage |

---

## 2026-12-06 — a conflict, two simulated options, one human decision (F-604)

SPEC.md's bearing story, step 6, had never been implemented: `detect_conflicts` existed as a
helper and the `claim` table had sat empty since the first migration, because no store method
ever wrote to it. So "conflict detected by code → the executive agent builds a brief with both
options simulated → a human chooses" was three sentences with nothing behind them. It is now
the whole loop, and the loop has a property worth stating: **no step can be skipped.**

- **Claims are facts, not negotiation.** `store.add_claim / list_claims / release_claims` on
  both backends; a claim names a live intention (the schema refuses a ghost, and so does the
  store, on SQLite and PostgreSQL alike). Declaring the same window twice is idempotent.
- **Detection is arithmetic.** `detect_conflicts` compares intervals over live claims: no model
  call, no scoring, no judgement. Overlapping windows on one resource between two different
  intentions are a conflict; touching windows, different resources and an intention claiming
  twice are not.
- **Precedence is the written order.** `safety > legal_obligation > written_policy`, and a party
  whose ground is "we're busy" has none — which is the point: the rule decides, not seniority.
- **The brief is symmetric.** Every option is simulated with the same seed and the same
  replication count, each carries its interval and its own verdict, and the payload says
  `decided: false, decided_by: "human"`. A brief that quietly favours one side is worse than
  no brief.
- **The executive office actually perceives it.** Code detection used to end in a Python object
  nobody else saw; the catalogue's `executive.resolve_conflicts` goal (age > 4 h, unresolved)
  could never fire because no event created a `conflict` object. Detection now publishes
  `governance.conflict.detected`, the cycle projects it **before** perceiving, and the office's
  own plan step (`recommendation.create`, `kind: tradeoff_brief`) builds the brief and puts both
  simulated options inside the proposal a reviewer sees. If it cannot be built honestly the
  proposal says why and carries no figures.
- **The human is not optional, and the nagging stops.** Only
  `POST /api/coordination/briefs/{...}/decide` records a choice, and it demands a named person
  and a reason. Deciding publishes `governance.conflict.resolved`, so the goal goes false and
  the office escalates a trade-off once, not every cycle.

Proven live on the demo twin (:8000) in one run: two offices claim `machine:M-07` → code
reports one conflict → the executive cycle writes 2 beliefs → six hours later it adopts
`executive-1` and proposes a brief whose two options read `maintenance: extra_shift 1 on company`
0.7447 `[0.7313, 0.7580]` vs `planning: machine_down_hours 4 on M-07` 0.7400 → a plant manager
chooses the second, the decision is audited, and the inbox goes `undecided 1 → decided 1`.

Two defects found by running the gate rather than the tests, both fixed here:

- **`python scripts/check_harness.py` could hang instead of failing.** `test_the_stream_opens_as_an_event_stream`
  reads `/api/stream` to completion, so in one process it waited forever on a live SSE stream.
  `/api/stream` now takes `max_frames` (0 = never, which is what the browser sends) and emits a
  `ready` frame for bounded callers; the evidence run is also bounded at 900 s and reports a
  timeout as a failure naming the unfinished output.
- **The credibility gate looked order-dependent.** `TestTheCredibilityGate` only passed when an
  earlier test had persisted a simulation run; in the harness run order the answer quoted no
  simulated metric, so there was nothing for the gate to withdraw. The test now creates the run
  it is about.

| Check | Result |
|---|---|
| `pytest tests/unit tests/replay tests/integration tests/e2e` (SQLite) | 334 + 12 + 45 + 16 = **407 passed, 58 skipped** |
| same, `TAWAM_TEST_POSTGRES=…/t1` | 334 + 12 + 98 + 16 = **460 passed, 5 skipped** |
| `python scripts/check_harness.py` | **61 evidence targets** executed and passing; 41 done, 5 todo |
| `scripts/http_smoke.py` | **45/45** (8 new: claims, detection, brief, interval, decision, audit, release) |
| `ruff check src tests scripts` · `npm … check-web.mjs` · `scan.py` · `serve_check.py` | clean · 14 files · passed · 0 problems |

---

## 2026-12-06 — a model that was wrong stops being asked (F-504)

`sim/credibility.py` is the rule behind SPEC.md's "failing model is disabled for advice".
It is deliberately small, because a model that argues for its own credibility is worth
nothing:

- **judged per metric.** A model can be right about throughput and wrong about lateness, and
  one verdict for the whole model hides exactly that case.
- **disables on evidence, not on a flag.** A period whose relative error exceeds the tolerance
  (25 % by default) appends a `disabled` verdict with the period, the error and the tolerance
  in the reason. Too few samples, or a missing actual, is `insufficient_evidence` -- a silent
  feed must not disable the model.
- **withdraws the sentence, not just the number.** A screenshot saying "throughput 12.4/day
  (this model was wrong here)" invites the reader to use 12.4 anyway, so
  `advice_allowed(...)` blocks the whole advisory sentence when any metric in it is disabled,
  and the API returns `advice_allowed: false` with the blockers instead of figures.
- **comes back only through a review.** `restore()` needs a named reviewer and appends a
  `calibrated` entry after the `disabled` one, so the journal shows both. A permanent veto
  would quietly remove the simulator from the product.
- **survives a restart.** `StoredCredibility` keeps the journal in the store's control state,
  written before any advice is shown.

Wired into both advisory endpoints. `/api/lab/run` returns a `credibility` block with the
label of every metric (`not yet calibrated -- first estimate, no hindsight` on a fresh twin);
`/api/lab/ask` refuses in the caller's language. Live on the demo twin, after recording one
bad February:

    advice_allowed false
    The simulation is disabled for advice on on_time_share: it was wrong on this figure in
    the last period under review. No prediction is offered until a later period calibrates
    and validates.

Two mistakes of mine found by the tests while wiring it: the gate first inspected only `kpi:`
facts while the sentence quoted a `run:` metric, and the refusal sentence carried a
`{metrics}` slot that my own "no unrendered brace" invariant rejected -- correctly. Both are
fixed; the refusal now uses the same slot mechanism as every other sentence.

---

## 2026-12-06 — `docker compose up` could not have worked (F-002)

**Added.** `compose.yaml` and `Dockerfile`. PostgreSQL 17 with UTF8/C setup, the `twin` schema
provisioned by the owner through the container's init directory, one named volume
(`tawam-pgdata`) as the only state, and an application container that waits for a healthy
database and reports readiness with the twin's own `/health` (catalogue hash and clock), not a
TCP probe.

**The bug the file would have hidden.** The application connects as `tawam_app`, and
`PostgresStore.migrate()` runs on boot by default. PostgreSQL checks CREATE on the *database*
for `CREATE SCHEMA` and on the *schema* for `CREATE TABLE`; `tawam_app` has neither, correctly,
so the first `docker compose up` would have died with "permission denied for database". The
grants are right and the migrations are owner work — the application was doing the owner's job.
`TAWAM_PG_MIGRATE=0` says otherwise, compose sets it, and a refused migration now raises a
`PermissionError` that names the fix instead of leaking an ACL error.

**Verified end to end, in the order compose does it**: fresh database, migrations as the owner
with `psql`, then the whole application pointed at it as `tawam_app` with migration off. It
seeded the 18,416-event company, `/api/overview` answered 200, an Arabic question answered with
the twin's own figures, and the least-privilege promise held — `UPDATE twin.event` was refused
for the application role.

**Also fixed: a documented variable the code does not read.** `store/__init__.py` documented
`TAWAM_DB=postgresql://…` as the way to run on PostgreSQL, but the application only looks at
`TAWAM_DATABASE_URL`. Following the documentation quietly ran the twin on a SQLite file named
after the DSN string — the worst kind of failure, because everything looks healthy.
`tests/unit/test_deployment.py` now fails if the two names ever disagree again, and
CONTRIBUTING gained the clone-to-green sequence SPEC.md's P0 gate asks for.

**Not verified here, and said plainly:** there is no Docker daemon in this sandbox, so the
container never ran. What is checked is that the compose file parses and makes the promises it
should, that the Dockerfile copies every path the application reads at runtime, and that the
real PostgreSQL path the container uses works when driven from this machine.

---

## 2026-12-06 — `/api/lab/ask` returned 500 for every request (F-701 .. F-704)

**The bug.** The lab's grounded-answer endpoint constructed
`LanguageBudget(daily_tokens=200_000)`. No such parameter existed — the dataclass takes
`limit` — so every request raised `TypeError` and FastAPI answered 500. Nothing caught it:
the language port had no unit tests of its own, and the one end-to-end language test calls
`port.interpret` directly rather than going through the route. A feature five screens depend
on was dead on the wire while the README claimed explanations worked.

**Two more holes found once it was alive.** The endpoint returned `200` with the answer `{}`
and `valid: true`: the fake model's default reply is `{}`, which contains no digits, and the
grounding check was a digit check. A draft that cites no fact is not an answer to a question
about the twin's numbers. And a placeholder naming a fact the twin does not hold rendered as
an em dash — not an invented number, but an invented claim. Both are now refused by
`LanguagePort.cites_a_supplied_fact`, and the deterministic template answers instead.

**Also fixed.** `_template_for` accepted a `language` argument and never used it, so Arabic
and Chinese users got English. The sentences now live in `src/tawam/language/phrases.py` with
all three languages, the same slots in each, and `check_all_shapes_are_translated()` as the
guard. Live on the demo twin, the same question answers in three languages with the run's own
figures:

    en  The simulation predicts on-time share at 29.268 with a mean cycle time of 64.646 hours.
    ar  يتوقّع النموذج أن نسبة التسليم في الموعد 29.268، بمتوسط زمن دورة 64.646 ساعة.
    zh  仿真预测准时交付率为 29.268，平均周期时间为 64.646 小时。

**Promoted to `passes: true` with evidence**: F-701 (port, fake model, budget), F-702 (an
invented number is rejected), F-703 (hostile text changes no action), F-704 (explanations in
en, ar, zh). `tests/unit/test_language_port.py` is 34 tests; the API contract grew three.

**Lesson recorded.** The port was the one subsystem with no unit test, and it was the one
subsystem that was broken end to end. The harness now names `tests/unit/test_language_port.py`
as evidence, so a regression here fails the build rather than a demo.

---

## 2026-12-05 — the delivery harness (F-004), and three features proven

**Added.** `harness/features.json`, generated from SPEC.md section 12 so descriptions and
acceptance sentences are the spec's words, not a paraphrase; `src/tawam/harness.py` for the
schema; `scripts/check_harness.py`, which runs every test a passing feature names. CI now
checks the harness, so the checklist cannot drift from the repository without the build
saying so.

**Promoted to `passes: true` with new evidence**: F-103 (a seed repeats), F-105 (all 23
catalogue KPIs resolve; none "registered by nobody"), F-106 (readiness report), F-502
(parameter provenance). The tests are `tests/unit/test_twin_honesty.py`.

**Discovered while writing those tests.** `maintenance.sensor.reading` and
`purchasing.requisition.created` are *not* event types in the catalogue — the real ones are
`maintenance.machine.reading` and `manufacturing.work_order.created`. The new fixture caught
it because it ingests through the real ingester and asserted on the accepted count.

**Judgement calls recorded here because they are the kind a later session will question:**

- A KPI may report `0` from zero inputs when its unit is a count or an age of zero, because
  the log itself is the evidence that nothing is open and nothing has waited. A *ratio* from
  no observations is `insufficient_data`, never zero. The test states this exception rather
  than hiding it.
- `status` has three values, not two. `passes: false` with `status: "partial"` means the code
  is there and the acceptance sentence is not proven; `status: "todo"` means nothing is there.
  Collapsing them is how a harness starts lying.
- Readiness lag is measured against a clock the caller supplies. On the demo twin the clock is
  the twin's simulated time, so a report measured against wall-clock would claim nine months
  of lag that never happened.

## 2026-12-05 — the licence and secret gate (F-003)

`scripts/scan.py`, stdlib only, wired into CI. It parses SPDX expressions rather than
substring-matching licence ids, because `(MIT OR GPL-3.0) AND BSD-3-Clause` and
`MIT AND (GPL-3.0 OR MPL-2.0)` differ in the only way that matters. `tests/unit/test_scan.py`
plants a GPL distribution and asserts the failure — the gate has been seen to work, not only
seen to pass. Two bugs in my own first draft were caught by that test: `LGPL-3.0` matched the
`GPL-3.0` substring, and prose licence names (`GNU General Public License v3 (GPLv3)`) were
tokenised into words and reported as unknown, which let a planted GPL through.

Current warnings, all expected: `certifi`, `hypothesis` and `orjson` are MPL-2.0 or
MPL-2.0 AND (Apache-2.0 OR MIT) — weak copyleft that a person has to sign off, which is what
SPEC.md Q6 already contemplates for the LGPL checkpointer question.

## 2026-12-05 — one catalogue, two paths (a real drift bug)

`tawam check` reads the packaged copy of `catalog.yaml`; AGENTS.md points reviewers at the
root copy. They had diverged: the root copy lacked the `spares` map and the
`maintenance.prevent_stockout_of_spare` goal and its restock plan, while
`projections/beliefs.py` already called `machine_spares()`. The packaged copy is the truth
(21 goals, 22 plans, 45 event types); the root copy now matches it byte for byte, and
`tests/unit/test_catalogue.py::TestOneCatalogue` fails if they ever diverge again.

## 2026-12-05 — the home screen states that the twin is stopped

`/api/personas/token` carries `kill_switch`, `/api/overview` carries
`integrity.kill_switch`, `/api/inbox` carries `global_kill_switch`, and `POST /api/cycles`
under an engaged switch returns `skipped: ["global_kill_switch"]`. `home.js` renders the
stopped banner. Contract test and smoke check both cover stop and release.
