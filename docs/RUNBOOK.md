# Runbook

What to do when the twin is wrong, slow, or gone. Written to be read **at 03:00 by someone who
did not build this**, so every procedure says what it proves and what it does not.

Everything here is a command that exists and has been run; none of it is aspirational. Where a
step needs a decision the owner has to make, it says so rather than guessing.

---

## 0. The five-minute health check

```bash
curl -s localhost:8000/health            # status, clock, event count, catalogue hash
curl -s localhost:8000/api/audit?limit=1 | python -m json.tool | head -20
python scripts/http_smoke.py --base http://127.0.0.1:8000
```

`/health` answering `ok` means the process is up and the database opened. It does **not** mean
the event feed is fresh — for that read `/api/overview` and look at `readiness`, which says which
sources are late and by how much. A twin that is quietly stale is worse than one that is down,
because the screens look right.

`http_smoke.py` walks the whole surface in sequence — inbox, decision, outbox, audit, replay
refusal, scenario, cycle, and the coordination round trip. 73 checks. It is the fastest honest
answer to "is this deployment working".

---

## 1. Restore drill (F-1101, the acceptance item)

```bash
PYTHONPATH=src python -m tawam.cli drill --db .tawam/twin.db
# or, for a backup someone handed you:
PYTHONPATH=src python -m tawam.cli inspect --db /backups/twin-2026-03-07.db
```

The drill **takes a backup, restores it into a scratch file, and compares the two**. It is not a
check that a file exists. It compares, and fails loudly on any disagreement:

| Check | What it proves |
|---|---|
| the copy opens and reports its contents | the file is a database, not a zero-length artefact |
| the event log is identical | same event count **and** same sequence range |
| the audit chain verifies in the restored copy | the copy's history is intact, recomputed from its own rows |
| the audit head is the same hash | the two files commit to the same last record |
| every projected object agrees | every screen would show the same thing |
| sampled event payloads agree | 200 strided payload hashes match, so equal counts are not hiding changed bytes |

Run it **weekly** and after any incident, not only before a release. A backup that has never been
restored is a guess.

**What the drill does not do:** it does not restart the service or touch the live database — it
opens the source read-only. Restoring *over* production is a separate, deliberately manual act:

```bash
# stop the service first; SQLite backup is a snapshot, not a live swap
systemctl stop tawam            # or: docker compose stop app
python -m tawam.cli backup --db .tawam/twin.db --out /backups/pre-restore.db   # keep the broken one
cp /backups/twin-2026-03-07.db .tawam/twin.db
systemctl start tawam
python scripts/http_smoke.py --base http://127.0.0.1:8000
```

Keep the broken copy. An incident you cannot re-examine is an incident you will repeat.

---

## 2. The audit chain does not verify

`/api/audit` returns `verification.ok: false` with `first_bad` naming the record. This is the one
alarm in the system that is never a false positive: the chain is recomputed from the rows, so a
failure means a row or its predecessor changed after it was written.

1. **Stop writes.** Engage the kill switch: `POST /api/kill-switch {"engaged": true}`. Agents
   stop before their next step; the executor stops before its next call.
2. **Preserve.** Copy the database file and the process log somewhere else before doing anything.
3. **Localise.** `first_bad` is the sequence number. Everything before it verified, so the damage
   is at or after that record. Compare against the most recent backup whose drill passed:
   `python -m tawam.cli inspect --db <backup>` prints its head hash and chain verdict;
   `python -m tawam.cli inspect-backup --db <backup>` reports the file's own event range and
   whether its chain still verifies, without opening it as the live twin.
4. **Decide, with the owner.** Either restore the last good backup (and lose the events after it)
   or keep the log and record the break in an incident report. Do not "fix" the hash. A rewritten
   chain is indistinguishable from a fabricated one, and that is the property the chain exists to
   provide.

---

## 3. The twin is stale (freshness alarm)

`/api/overview → readiness.sources[]` names each source with `late_seconds` and a verdict. The
runbook rule:

- **one source late**: the connector, not the twin. Check the feed; the twin's ingest is
  idempotent, so replaying a batch is safe and duplicates are ignored by `(source, event_id)`.
- **every source late**: the clock or the ingester. Compare `/health → clock` with the wall clock.
  The demo twin runs on an explicit clock (`twin.now_iso` plus an offset); a production twin
  follows real time.
- **the ingester is rejecting**: `/api/readiness` carries `reasons` with counts. `undeclared_event_type`
  means the catalogue and the source disagree — a deployment problem, not a data problem.

Never "catch up" by advancing the clock. That fabricates history, and every projection will
believe it.

---

## 4. The simulator is wrong (F-504's gate, in the field)

The credibility journal gives each metric a verdict. When a metric is `disabled`, `/api/lab/run`
and `/api/lab/ask` withdraw the figure and say why, naming the period, the error and the
tolerance.

To re-enable, the model must be **validated on a later period**, not merely re-run:

```bash
PYTHONPATH=src python -m tawam.cli credibility --db .tawam/twin.db           # verdicts and journals
# after the later period has closed and been compared:
PYTHONPATH=src python -m tawam.cli credibility --db .tawam/twin.db \
    --restore on_time_share --reviewed-by plant.manager --reason "March closed within 6%"
```

The restore demands a named reviewer and appends a `calibrated` entry **after** the `disabled`
one, so the journal shows both. It is not possible to make the earlier verdict disappear.

---

## 5. A conflict is open and nobody has decided

```bash
curl -s 'localhost:8000/api/coordination/inbox' | python -m json.tool
```

Each row says `has_brief`, `decided`, `age_hours`. A conflict with `has_brief: false` means the
executive office has not yet built the trade-off (its goal fires above four hours). A conflict
with `decided: false` is waiting for a person — deliberately: no code path chooses.

If the office is escalating a conflict that is already settled, the resolution event was not
written. `POST /api/coordination/briefs/decide` writes it; a decision made by any other means
does not, and the office will keep asking.

---

## 6. Load: is it slower than it was

```bash
PYTHONPATH=src python -m tawam.cli loadtest --db /tmp/load.db --reads 50 --writes 20 --decisions 10
```

Read, write and decision paths are measured against a budget held in `tawam/ops/loadtest.py`. A
regression fails the command. The budgets are promises for the reference machine — a small box —
so treat a failure as "investigate", not "the machine is old".

Decisions are measured through the governed approval path with the role the proposal actually
names. A refusal is fast and would flatter the numbers, so the load test treats a wrong-role
outcome as an error rather than a sample.

---

## 7. Retention and personal data

```bash
PYTHONPATH=src python -m tawam.cli retention --db .tawam/twin.db
```

The plan reports, per data class, what is held, the retention period, and what is due. It also
says, in the payload and on the screen, that **it does not delete event history**: the log is
append-only by design, and a period that requires events to disappear needs an archival
boundary — export a period, verify it, drop the partition — which is an infrastructure decision.

`pseudonymise` clears an actor reference from live state and requires a named reviewer. Event
payload hashes are unchanged, so the history stays verifiable while the person is no longer
named by it. That is the honest limit of what this system can do in place.

The retention periods shipped here are **defaults, not a legal position**. The applicable law is
named by the owner (SPEC.md §8); override the periods and the plan will say
`period_source: "configured"`.

---

## 8. A spreadsheet import was refused

A steward with a CSV gets a report, not an exception. Every refused row carries the line
number a spreadsheet shows, the raw row, a `reason`, a `detail` naming the value, and — only
when the fix is obvious — a corrected row to paste back.

```bash
# see what would happen, without writing anything
PYTHONPATH=src python -m tawam.cli import-csv --csv export.csv --mapping export.mapping.json \
  --db .tawam/twin.db --dry-run
# then, once the report is clean, drop --dry-run
```

| reason | what the steward does |
|---|---|
| `missing_field` | fill the named column on that line |
| `bad_date` | use `YYYY-MM-DD`; `03/04/2026` is refused because it is two different days |
| `undeclared_event_type` | fix the typo — the detail names the closest declared type |
| `wrong_field_count` | the row lost a column; re-export it rather than editing by hand |
| `duplicate` (counted, not a rejection) | nothing: the log already holds that event |

A **mapping** that names a column the file does not have is refused before any row is read
(`422`, exit code 2), so a bad mapping can never leave a half-imported file. Rows are written
through the same ingester as the live feed, so the catalogue, the clock bounds and the
dead-letter queue all apply; a dry run reports `dry_run: true` and writes nothing.

The same two endpoints exist over HTTP: `GET /api/import/mapping` for the smallest working
mapping, `POST /api/import/csv` with `{csv, mapping, source, dry_run}`.

---

## 9. The ERP and the twin disagree

```bash
PYTHONPATH=src python -m tawam.cli reconcile --db .tawam/twin.db
# against a real site:
TAWAM_ERPNEXT_URL=https://erp.example.com TAWAM_ERPNEXT_KEY=… TAWAM_ERPNEXT_SECRET=… \
  PYTHONPATH=src python -m tawam.cli reconcile --db .tawam/twin.db
```

Exit code 1 means drift. Each line names the doctype, the object type, the **direction** and a
number; the direction is the whole point, because the remedy differs:

| kind | what it means | who acts |
|---|---|---|
| `missing_in_twin` | the ERP has a document the twin never received | the adapter's feed — is the export window right? |
| `missing_in_erp` | the twin holds something the ERP does not | usually a test or seeded record; never "fix" the ERP |
| `cancelled_in_erp` | the ERP withdrew a document the twin still shows open | the feed again: a cancellation event was missed |
| `total` | the money differs on records both sides hold | finance, on the named documents |
| `unscored` | a total nobody stated | the data owner, not the reconciler |

Two rules. **The adapter cannot write**: it has one verb, `GET`, and a write attempt fails at
the call site rather than at the ERP. **An unreachable ERP is `incomplete`, not `in sync`** — if
the report could not read a doctype it says so, and the endpoint answers 409 either way.

---

## 10. Cash is getting tight

```bash
PYTHONPATH=src python -m tawam.cli cash --db .tawam/twin.db
```

The command prints the balance, the daily net outflow and the runway, then the **inputs** the
number was computed from. Read them before acting:

| what you see | what it means |
|---|---|
| `position NOT KNOWN: finance has recorded no cash forecast` | the twin has no forecast event; ask finance for one rather than reading an old spreadsheet |
| a runway that moved a lot since yesterday | check the inputs: a large `payments_received_since` or a changed `daily_outflow` in the forecast |
| `open purchase order(s)` high | ordered but not received is committed money — it is why the runway is short |

To price a decision before taking it, ask about the proposal, not about a guess:

```bash
python -m tawam.cli cash --db .tawam/twin.db --proposal P-2026…
#   commits 60,000.00
#   runway   91.3 -> 86.3 (-5.00 days)
```

This **does not decide the proposal** and there is no route that spends: F-603 is a view. If the
number is wrong, the fix is in the forecast event, not in the screen — the screen recomputes from
the same formula the finance KPI uses.

---

## 11. Escalation

| Situation | Who |
|---|---|
| chain broken, data loss, restore over production | the owner, immediately |
| a metric disabled in production, or restored | the owner (they name the reviewer) |
| a source feed failing | whoever owns that source |
| slow screens, budget failures | the team that ships this |
| a conflict nobody decides | the named approver on the proposal |

Nothing in this runbook requires reading source code. If a step does, the step is incomplete —
fix the step.
