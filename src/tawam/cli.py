"""``tawam``: the operator's console for one twin.

SPDX-License-Identifier: Apache-2.0

Every command here is a thin, readable wrapper over a library call the tests already exercise,
so the CLI cannot drift from the product. The point of the tool is to answer, from a terminal,
the questions a release engineer asks before handing a build over:

* is the catalogue valid, and which version is it?
* what does the twin hold, and is the audit chain still intact?
* can the log be replayed into an empty database with the same result?

    tawam check                     validate catalog.yaml
    tawam inspect                   counts, clock, integrity, pending approvals
    tawam replay --database other.db rebuild a twin from .tawam/twin.db
    tawam verify                    verify the audit chain only (exit code tells the story)
"""

from __future__ import annotations

import argparse
import os
import sys
from pathlib import Path


def _state(database: str = ""):
    if database:
        os.environ["TAWAM_DB"] = str(Path(database).expanduser().resolve())
    from tawam.api.state import build_state

    return build_state()


def _db_path(args: argparse.Namespace) -> str:
    """The database the command acts on, wherever the operator put the flag.

    ``tawam --database X inspect`` and ``tawam inspect --db X`` mean the same thing, and both
    are written in the runbook. Before this, only the first form parsed, so a procedure that a
    person copies at 03:00 failed on argument parsing -- the worst possible place to fail.
    """
    return getattr(args, "db", "") or getattr(args, "database", "")


def _resolve(database: str = "") -> Path:
    """The file the twin would use, without building the whole application around it."""
    if database:
        return Path(database).expanduser().resolve()
    from tawam.runtime_paths import runtime_data_dir

    return Path(os.environ.get("TAWAM_DB", runtime_data_dir() / "twin.db")).resolve()


def cmd_check(_args: argparse.Namespace) -> int:
    from tawam.catalog import check_catalogue, load_catalogue

    catalogue = load_catalogue()
    report = check_catalogue(catalogue)
    from tawam.contracts import sha256_of

    digest = sha256_of({"version": catalogue.version,
                        "departments": sorted(catalogue.department_ids),
                        "actions": sorted(catalogue.known_actions)})
    print(f"catalogue {catalogue.version}  hash {digest}")
    print(f"  offices: {report.offices}")
    print(f"  event types: {report.event_types}")
    print(f"  goals: {report.goals}   plans: {report.plans}   actions: {report.actions}")
    for warning in report.warnings:
        print(f"WARN {warning}", file=sys.stderr)
    for error in report.errors:
        print(f"ERROR {error}", file=sys.stderr)
    print("catalogue is valid" if report.ok else "catalogue is INVALID")
    return 0 if report.ok else 1


def cmd_inspect(args: argparse.Namespace) -> int:
    state = _state(_db_path(args))
    pending = state.store.list_proposals(status="pending", limit=500)
    report = state.audit.verify()
    print(f"database      {type(state.store).__name__}  {state.store.path}"
          if hasattr(state.store, "path") else f"database      {type(state.store).__name__}")
    print(f"clock         {state.now_iso()}")
    print(f"events        {state.store.event_count()}")
    print(f"agents        {len(state.store.list_agents())}")
    print(f"proposals     {len(pending)} pending")
    print(f"audit chain   {'intact' if report.ok else 'BROKEN'} "
          f"({report.records} records, head {report.head[:16]}…)")
    return 0 if report.ok else 1


def cmd_verify(args: argparse.Namespace) -> int:
    state = _state(_db_path(args))
    report = state.audit.verify()
    print(f"records {report.records}")
    print(f"head    {report.head}")
    if not report.ok:
        print(f"broken at record {report.first_bad}: {report.detail}", file=sys.stderr)
        return 1
    print("chain verified")
    return 0


def cmd_readiness(args: argparse.Namespace) -> int:
    """Gate L0: what the feed is worth, printed for the person who has to accept it."""
    from tawam.ingest.readiness import build_report

    state = _state(_db_path(args))
    report = build_report(state.store, state.catalogue, clock=state.now).as_dict()
    print(f"as of        {report['as_of']}")
    print(f"acceptance   {report['acceptance']} (a person accepts it; the twin only measures)")
    print(f"events       {report['event_total']}")
    if not report["sources"]:
        print("no data; nothing to accept")
        return 0
    rows = []
    for row in report["sources"]:
        completeness = row["completeness"]["rate"]
        share = row["start_complete"]
        lag = row["coverage"]["lag_minutes"]
        rows.append((
            row["source"],
            str(row["events"]),
            "-" if completeness is None else f"{completeness:.0%}",
            f"{share['paired']}/{share['started']} ({share['share']:.0%})",
            str(row["duplicates"]["count"]),
            str(row["clock_skew"]["future_events"]),
            "-" if lag is None else f"{lag:,.0f}",
        ))
    labels = ("source", "events", "complete", "start/complete", "dups", "future", "lag min")
    widths = [max(len(labels[i]), *(len(r[i]) for r in rows)) for i in range(len(labels))]
    print("  ".join(label.rjust(widths[i]) for i, label in enumerate(labels)))
    for row in rows:
        print("  ".join(cell.rjust(widths[i]) for i, cell in enumerate(row)))
    for row in report["sources"]:
        for note in row["notes"]:
            print(f"  note ({row['source']}): {note}")
    return 0


def cmd_replay(args: argparse.Namespace) -> int:
    """Rebuild a twin from a log and prove the two agree, event for event."""
    from tawam.governance import AuditLog
    from tawam.projections import ProjectionRunner
    from tawam.store.sqlite import SQLiteStore

    origin = _state(_db_path(args))
    source = origin.store
    target_path = Path(args.into).expanduser().resolve()
    if target_path.exists() and not args.force:
        print(f"{target_path} exists; pass --force to replace it", file=sys.stderr)
        return 2
    if target_path.exists():
        target_path.unlink()
    target = SQLiteStore(target_path)
    copied = 0
    cursor = 0
    while True:
        batch = source.read_events(after_seq=cursor, limit=1000)
        if not batch:
            break
        for record in batch:
            target.append_event(record.event, record.payload_hash)
            cursor = record.seq
        copied += len(batch)
    applied = ProjectionRunner(target).run()

    # The audit chain is a governance record, not a projection: it is carried across verbatim,
    # because a rebuilt twin that could not prove *who approved what* would be a different twin.
    audit_rows = list(reversed(origin.store.audit_rows(limit=1_000_000)))  # oldest first
    copied_audit = target.import_audit(audit_rows)

    # The agent registry is earned autonomy, not a projection: it is carried across as it is.
    copied_agents = 0
    for entry in origin.store.list_agents():
        target.upsert_agent(entry)
        copied_agents += 1

    source_report = origin.audit.verify()
    rebuilt_report = AuditLog(target).verify()
    print(f"events copied  {copied}")
    print(f"projections    {applied}")
    print(f"audit records  {copied_audit} (head {source_report.head[:16]}…)")
    print(f"agents         {copied_agents}")
    print(f"source events  {source.event_count()}   target events {target.event_count()}")
    ok = (source.event_count() == target.event_count()
          and source_report.head == rebuilt_report.head
          and rebuilt_report.ok)
    print("replay agrees" if ok else "REPLAY MISMATCH")
    target.close()
    return 0 if ok else 1


def cmd_backup(args: argparse.Namespace) -> int:
    """Take a snapshot and say what is in it. The drill is a separate command, on purpose."""
    from tawam.ops.backup import backup_sqlite

    report = backup_sqlite(_resolve(_db_path(args)), args.out)
    print(f"backup         {report.path}"
          f" ({report.bytes:,} bytes, {report.duration_seconds:.2f}s)")
    print(f"events         {report.events:,}")
    print(f"audit records  {report.audit_records:,} (head {report.audit_head[:16]}…)")
    print("a backup that has never been restored is a guess; run: tawam drill")
    return 0


def cmd_inspect_backup(args: argparse.Namespace) -> int:
    """Read a backup file without a twin. Works on a file someone handed you."""
    from tawam.ops.backup import inspect

    report = inspect(_db_path(args))
    print(f"path           {report['path']} ({report['bytes']:,} bytes)")
    seq = report["seq"]
    print(f"events         {report['events']:,}  seq {seq['first']}..{seq['last']}")
    recorded = report["recorded_at"]
    print(f"recorded_at    {recorded['oldest']} .. {recorded['newest']}")
    print(f"audit records  {report['audit_records']:,} (head {report['audit_head'][:16]}…)")
    chain = report["chain"]
    verdict = "verifies" if chain.get("ok") else f"BROKEN at {chain.get('first_bad')}"
    print(f"audit chain    {verdict}")
    return 0 if chain.get("ok") else 1


def cmd_drill(args: argparse.Namespace) -> int:
    """F-1101 acceptance: back up, restore, compare, and fail on any disagreement."""
    from tawam.ops.backup import restore_drill

    report = restore_drill(_resolve(_db_path(args)))
    print(f"backup         {report.backup.events:,} events,"
          f" {report.backup.bytes:,} bytes, {report.backup.duration_seconds:.2f}s")
    for check in report.checks:
        print(f"  {'PASS' if check.ok else 'FAIL'}  {check.name}  :: {check.detail}")
    print(f"drill          {'succeeded' if report.ok else 'FAILED'}"
          f" in {report.duration_seconds:.2f}s")
    if not report.ok:
        for check in report.failures:
            print(f"  a restore would lose: {check.name} ({check.detail})", file=sys.stderr)
    return 0 if report.ok else 1


def cmd_retention(args: argparse.Namespace) -> int:
    """Report what is held per data class. Reads only; never rewrites the log."""
    from tawam.ops import retention

    # The twin's clock, not wall-clock: an operator comparing this report with a screen must see
    # the same instant. With wall-clock the same command gave a different "as of" on each run.
    plan = retention.plan(args.state.store, catalogue=args.state.catalogue,
                          as_of=args.state.now())
    print(f"as of          {plan.as_of}  (periods: {plan.period_source})")
    for holding in plan.holdings:
        period = f"{holding.retention_days}d" if holding.retention_days else "no period"
        print(f"  {holding.data_class:<13} {holding.objects:>7,} objects  {period:<9}"
              f" due {holding.due}  overdue {holding.overdue}")
    print(f"action needed  {plan.action_required}")
    if plan.needs_archival_boundary:
        print("NEEDS an archival boundary: events cannot be deleted from an append-only log")
    else:
        print("nothing is past its period")
    return 0


def cmd_loadtest(args: argparse.Namespace) -> int:
    """Measure read, write and decision paths against the shipped budget."""
    from tawam.ops import loadtest

    report = loadtest.run(args.state, reads=args.reads, writes=args.writes,
                          decisions=args.decisions)
    for measurement in report.measurements:
        print(f"  {measurement.name:<9} n={len(measurement.samples):<3}"
              f" p50 {measurement.p50:.3f}s  p95 {measurement.p95:.3f}s"
              f"  {measurement.throughput:,.0f}/s"
              f"  budget {measurement.budget.get('p50')}/{measurement.budget.get('p95')}s"
              f"  {'ok' if measurement.ok else 'OVER BUDGET'}")
    verdict = "within budget" if report.ok else "OVER BUDGET: " + ", ".join(report.failures)
    print(f"load test      {verdict} in {report.duration_seconds:.1f}s"
          f" over {report.events:,} events")
    return 0 if report.ok else 1


def cmd_import_csv(args: argparse.Namespace) -> int:
    """Import a CSV and print the validation report SPEC.md asks for."""
    import json

    from tawam.ingest.csv_import import import_csv

    mapping = json.loads(Path(args.mapping).expanduser().read_text(encoding="utf-8"))
    text = Path(args.csv).expanduser().read_text(encoding="utf-8-sig")
    state = _state(_db_path(args))
    report = import_csv(state.store, state.catalogue, text=text, mapping=mapping,
                        source=args.source, dry_run=args.dry_run, clock=state.now)
    payload = report.as_dict(limit=args.limit)

    if payload["mapping_problems"]:
        print("mapping problems (nothing was imported):", file=sys.stderr)
        for problem in payload["mapping_problems"]:
            print(f"  - {problem}", file=sys.stderr)
        return 2

    print(f"rows           {payload['rows']}")
    print(f"accepted       {payload['accepted']}"
          f"{'  (dry run: nothing written)' if args.dry_run else ''}")
    print(f"duplicates     {payload['duplicates']}")
    print(f"rejected       {payload['rejected']}")
    for reason, count in payload["reasons"].items():
        print(f"  {reason:<26} {count}")
    for problem in payload["problems"]:
        print(f"  line {problem['line']}: {problem['reason']} :: {problem['detail']}")
        if problem["fix"]:
            print(f"    suggested row: {problem['fix']}")
    if payload["problems_truncated"]:
        print(f"  ... {payload['problems_truncated']} more rejected row(s) not shown")
    for note in payload["notes"]:
        print(f"note           {note}")
    return 0 if payload["ok"] else 1


def cmd_cash(args: argparse.Namespace) -> int:
    """The cash view: the position, what is committed, and what a purchase would cost (F-603)."""
    from tawam.kpi.cash import cash_position, project, purchase_impact, scheduled_outflows

    state = _state(_db_path(args))
    position = cash_position(state.store, as_of=state.now()).as_dict()
    print(f"as of          {position['as_of']}")
    if position["known"]:
        print(f"balance        {position['balance']:,.2f}")
        print(f"daily outflow  {position['daily_outflow']:,.2f}   "
              f"net {position['daily_net_outflow']:,.2f}")
        print(f"runway         {position['runway_days']:,.1f} days")
    else:
        print(f"position       NOT KNOWN: {position['reason']}")
    for row in position["inputs"]:
        print(f"  input {row['name']:<24} {row['value']:>14,.2f}  from {row['from']}")
    outflows = scheduled_outflows(state.store)
    print(f"committed      {outflows['open_purchase_orders']} open purchase order(s), "
          f"{outflows['open_purchase_value']:,.2f}")

    if args.proposal:
        impact = purchase_impact(state.store, args.proposal, clock=state.now)
        print(f"proposal       {impact['proposal_id']} · {impact['action']}")
        if not impact.get("computed"):
            print(f"  not projected: {impact['reason']}")
            return 1
        delta = impact["delta"]
        print(f"  commits      {impact['outflow']:,.2f}")
        print(f"  runway       {impact['baseline']['runway_days']:,.1f} -> "
              f"{impact['proposed']['runway_days']:,.1f} ({delta['runway_days']:+,.1f} days)")
        return 0
    if args.outflow:
        projection = project(state.store, float(args.outflow), as_of=state.now).as_dict()
        delta = projection["delta"]
        print(f"if {args.outflow:,.2f} is committed:")
        print(f"  runway       {projection['baseline']['runway_days']} -> "
              f"{projection['proposed']['runway_days']} ({delta['runway_days']} days)"
              if projection["changes"] else f"  not projected: {projection['note']}")
        return 0
    return 0


def cmd_reconcile(args: argparse.Namespace) -> int:
    """Compare the twin with the ERP and print every difference, by direction (F-902)."""
    import os

    from tawam.ingest.erpnext import (
        ErpNextAdapter,
        HttpTransport,
        ReadScope,
        SampleErpNext,
        reconcile,
    )

    state = _state(_db_path(args))
    if args.sample or not os.environ.get("TAWAM_ERPNEXT_URL"):
        adapter = SampleErpNext.from_twin(state.store, as_of=state.now())
        print("adapter        sample (TAWAM_ERPNEXT_URL is not set; no network call is made)")
    else:
        adapter = ErpNextAdapter(HttpTransport(
            os.environ["TAWAM_ERPNEXT_URL"],
            api_key=os.environ.get("TAWAM_ERPNEXT_KEY", ""),
            api_secret=os.environ.get("TAWAM_ERPNEXT_SECRET", ""),
        ), ReadScope())
        print(f"adapter        {adapter.name} at {os.environ['TAWAM_ERPNEXT_URL']}")

    report = reconcile(adapter, state.store, as_of=state.now())
    payload = report.as_dict()
    scope = adapter.write_scope()
    print(f"as of          {payload['as_of']}")
    print(f"scope          {', '.join(scope['methods'])} only; "
          f"{scope['writes']} write paths")
    print(f"verdict        {payload['verdict']}")
    for row in payload["compared"]:
        print(f"  {row['doctype']:<16} erp {row['erp']:>6}  twin {row['twin']:>6}"
              f"  cancelled in erp {row['cancelled_in_erp']}")
    for item in payload["drift"]:
        print(f"  DRIFT {item['kind']:<16} {item['object_type']:<14} {item['detail']}")
        if item["sample"]:
            print(f"        e.g. {', '.join(item['sample'])}")
    for line in payload["unreachable"]:
        print(f"  UNREACHED {line}", file=sys.stderr)
    for note in payload["notes"]:
        print(f"note           {note}")
    return 0 if payload["ok"] else 1


def _subparsers(parser: argparse.ArgumentParser) -> list[argparse.ArgumentParser]:
    """Every sub-command parser, so a shared flag is defined once."""
    for action in parser._actions:
        if isinstance(action, argparse._SubParsersAction):
            return list(action.choices.values())
    return []


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="tawam", description="Operate one twin.")
    parser.add_argument("--database", default="", help="SQLite file (default .tawam/twin.db)")
    sub = parser.add_subparsers(dest="command", required=True)

    sub.add_parser("check", help="validate the catalogue").set_defaults(func=cmd_check)
    sub.add_parser("inspect", help="counts, clock and integrity").set_defaults(func=cmd_inspect)
    sub.add_parser("readiness", help="gate L0: completeness, pairing, duplicates, lag"
                   ).set_defaults(func=cmd_readiness)
    sub.add_parser("verify", help="verify the audit chain").set_defaults(func=cmd_verify)
    replay = sub.add_parser("replay", help="rebuild a twin from the log")
    replay.add_argument("--into", required=True, help="new SQLite file to build")
    replay.add_argument("--force", action="store_true", help="replace the target if it exists")
    replay.set_defaults(func=cmd_replay)

    backup = sub.add_parser("backup", help="snapshot the database, without restoring it")
    backup.add_argument("--db", dest="database", default="", help="SQLite file to copy")
    backup.add_argument("--out", required=True, help="destination file (must not exist)")
    backup.set_defaults(func=cmd_backup)

    inspect_backup = sub.add_parser("inspect-backup",
                                    help="read a backup file, with its audit chain verdict")
    inspect_backup.add_argument("--db", dest="database", required=True, help="backup file")
    inspect_backup.set_defaults(func=cmd_inspect_backup)

    drill = sub.add_parser("drill", help="F-1101: back up, restore, compare")
    drill.add_argument("--db", dest="database", default="", help="SQLite file to drill")
    drill.set_defaults(func=cmd_drill)

    retention = sub.add_parser("retention", help="what is held per data class, and what is due")
    retention.set_defaults(func=cmd_retention)

    loadtest = sub.add_parser("loadtest", help="measure read, write and decision budgets")
    loadtest.add_argument("--db", default="", help="SQLite file (default .tawam/twin.db)")
    loadtest.add_argument("--reads", type=int, default=20)
    loadtest.add_argument("--writes", type=int, default=10)
    loadtest.add_argument("--decisions", type=int, default=5)
    loadtest.set_defaults(func=cmd_loadtest)

    csv_parser = sub.add_parser("import-csv", help="import a CSV with a column mapping")
    csv_parser.add_argument("--csv", required=True, help="the CSV file to import")
    csv_parser.add_argument("--mapping", required=True,
                            help="JSON file: target field -> column name")
    csv_parser.add_argument("--source", default="csv", help="source name recorded on the events")
    csv_parser.add_argument("--dry-run", action="store_true",
                            help="validate and report without writing")
    csv_parser.add_argument("--limit", type=int, default=50,
                            help="how many rejected rows to print in full")
    csv_parser.set_defaults(func=cmd_import_csv)

    reconcile_parser = sub.add_parser("reconcile",
                                       help="compare the twin with the ERP and report drift")
    reconcile_parser.add_argument("--sample", action="store_true",
                                  help="use the shipped stand-in even if an ERP URL is set")
    reconcile_parser.set_defaults(func=cmd_reconcile)

    cash_parser = sub.add_parser("cash", help="the cash position and what a purchase costs")
    cash_parser.add_argument("--outflow", type=float, default=None,
                             help="project the runway with this amount committed")
    cash_parser.add_argument("--proposal", default="",
                             help="project the effect of one pending proposal (never decides it)")
    cash_parser.set_defaults(func=cmd_cash)

    # The same flag on every sub-command: the runbook uses both spellings, and a procedure that
    # errors on parsing is a procedure nobody trusts. Commands that already define it keep the
    # definition they have, because for them the flag names a backup file rather than the twin.
    for child in _subparsers(parser):
        if not any("--db" in action.option_strings for action in child._actions):
            child.add_argument("--db", default="", help=argparse.SUPPRESS)

    args = parser.parse_args(argv)
    # The new operations read the twin through the same state the API builds, so a runbook step
    # sees exactly what a screen sees. The two backup commands read a file and need no state.
    if args.command in ("retention", "loadtest"):
        args.state = _state(_db_path(args))
    try:
        return int(args.func(args))
    except KeyboardInterrupt:  # pragma: no cover - interactive only
        return 130


if __name__ == "__main__":
    raise SystemExit(main())
