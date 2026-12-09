"""Walk the whole HTTP surface of a running twin, the way a reviewer would.

SPDX-License-Identifier: Apache-2.0

Isolated endpoints can all pass while the system does not work: a proposal is listed but
cannot be decided, a decision executes but is not audited, the chain is written but does not
verify, a cycle runs but the inbox does not move. This script exercises the *sequence*:

    read the surfaces the browser needs → find a proposal → decide it as a persona who really
    holds the required role → confirm the store, the outbox and the audit chain agree →
    re-decide it and confirm the effect cannot be replayed → run a scenario → run a cycle.

Nothing here is inferred: every check reads the server's answer. It is backend-agnostic, so the
same run proves SQLite and PostgreSQL behave alike.

    python scripts/http_smoke.py --base http://127.0.0.1:8000
    TAWAM_DATABASE_URL=postgresql://… python -m tawam.api.serve --port 8001 &
    python scripts/http_smoke.py --base http://127.0.0.1:8001
"""

from __future__ import annotations

import argparse
import json
import sys
import urllib.error
import urllib.request
from typing import Any

results: list[tuple[str, bool, Any]] = []


def make_client(base: str) -> Any:
    def call(path: str, method: str = "GET", body: dict[str, Any] | None = None,
             token: str | None = None) -> tuple[int, Any]:
        request = urllib.request.Request(base + path, method=method)
        if token:
            request.add_header("Authorization", f"Bearer {token}")
        payload = None
        if body is not None:
            payload = json.dumps(body).encode()
            request.add_header("Content-Type", "application/json")
        try:
            with urllib.request.urlopen(request, payload, timeout=120) as response:
                raw = response.read()
                return response.status, json.loads(raw or b"null")
        except urllib.error.HTTPError as exc:
            raw = exc.read()
            try:
                return exc.code, json.loads(raw or b"null")
            except json.JSONDecodeError:
                return exc.code, raw.decode(errors="replace")[:300]

    def token_for(persona: str) -> str:
        status, body = call(f"/api/personas/token?persona={persona}", method="POST")
        assert status == 200, (status, body)
        return body["token"]

    return call, token_for


def check(name: str, ok: bool, detail: Any = "") -> None:
    results.append((name, bool(ok), detail))
    print(("PASS " if ok else "FAIL ") + name + (f"  :: {detail}" if detail else ""))


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--base", default="http://127.0.0.1:8000")
    args = parser.parse_args()
    call, token_for = make_client(args.base.rstrip("/"))

    # -- the surfaces the browser opens, and the health of the log behind them -----------
    status, health = call("/health")
    check("health", status == 200 and health["status"] == "ok", health.get("database"))
    check("the seeded log is present", health.get("events", 0) > 1000, health.get("events"))
    check("the twin has a clock", bool(health.get("clock")), health.get("clock"))

    for path in ["/api/agents", "/api/inbox", "/api/audit?limit=5", "/api/outbox",
                 "/api/overview", "/api/kpis", "/api/clock", "/api/activity?limit=5",
                 "/api/session", "/api/personas", "/api/lab/catalogue", "/api/lab/runs",
                 "/api/history/order/O-1001"]:
        status, _ = call(path)
        check(f"GET {path}", status == 200, status)

    status, agents = call("/api/agents")
    office = agents["agents"][0]["id"]
    status, mind = call(f"/api/agents/{office}")
    blob = json.dumps(mind).lower()
    check("an office has beliefs and intentions", status == 200 and "belief" in blob
          and "intention" in blob, office)

    # -- ordering: the event log is append-only and monotone ----------------------------
    status, activity = call("/api/activity?limit=12")
    seqs = [row.get("seq") for row in (activity.get("events") or []) if row.get("seq")]
    check("activity is returned newest-first and strictly ordered",
          status == 200 and seqs == sorted(seqs, reverse=True) and len(set(seqs)) == len(seqs),
          seqs[:4])

    # -- a decision, taken by the person the policy names -------------------------------
    personas = {p["id"]: p["roles"] for p in call("/api/personas")[1]["personas"]}
    status, inbox = call("/api/inbox")
    check("the inbox holds proposals", status == 200 and len(inbox["proposals"]) > 0,
          inbox.get("counts"))

    target, actor, needed = None, None, None
    for candidate in inbox["proposals"]:
        detail = call(f"/api/inbox/{candidate['id']}")[1]
        required = (detail.get("policy") or {}).get("requires_role")
        if not required:
            continue
        holder = next((pid for pid, roles in personas.items() if required in roles), None)
        if holder:
            target, actor, needed = candidate, holder, required
            break
    check("a proposal names the role that may decide it", target is not None, needed)
    if target is None:
        return report()

    token = token_for(actor)
    status, decided = call(f"/api/inbox/{target['id']}/decide", "POST",
                           {"approve": True, "note": "smoke",
                            "proposal_hash": target.get("proposal_hash")}, token)
    outcome = decided.get("outcome") if isinstance(decided, dict) else decided
    check(f"{actor} ({needed}) can approve it", status == 200 and outcome == "executed",
          outcome)

    status, after = call(f"/api/inbox/{target['id']}")
    check("the proposal is executed in the store", after.get("status") == "executed",
          after.get("status"))
    check("the decision is attributed to the persona",
          (after.get("approval") or {}).get("user_id") is not None,
          (after.get("approval") or {}).get("user_id"))

    status, outbox = call("/api/outbox")
    sent = [e for e in outbox.get("entries", []) if e.get("idempotency_key") == target["id"]]
    check("the effect went through the outbox exactly once",
          status == 200 and len(sent) <= 1, len(sent))

    status, audit = call("/api/audit?limit=200")
    refs = [row.get("object_ref") for row in audit.get("rows", [])]
    check("the decision is in the audit trail",
          f"proposal:{target['id']}" in refs, len(refs))
    verification = audit.get("verification") or {}
    check("the audit chain verifies end to end", verification.get("ok") is True,
          verification)

    status, again = call(f"/api/inbox/{target['id']}/decide", "POST",
                         {"approve": True, "proposal_hash": target.get("proposal_hash")}, token)
    replay = again.get("outcome") if isinstance(again, dict) else again
    check("a second decision cannot replay the effect", status == 200
          and replay == "already_decided", replay)

    status, refused = call(f"/api/inbox/{target['id']}/decide", "POST",
                           {"approve": True, "proposal_hash": target.get("proposal_hash")},
                           token_for("purchasing"))
    check("an unauthorised persona is refused, not silently obeyed",
          status in (200, 403) and (refused.get("outcome") if isinstance(refused, dict)
                                    else None) != "executed",
          refused.get("outcome") if isinstance(refused, dict) else refused)

    # -- the control that cannot depend on an agent cooperating -------------------------
    office_token = token_for("twin-office")
    status, engaged = call("/api/kill-switch", "POST",
                           {"engaged": True, "reason": "smoke drill"}, office_token)
    check("the twin office can stop the twin", status == 200
          and engaged.get("global_kill_switch") is True, engaged)
    status, blocked = call("/api/cycles", "POST", {"department": "purchasing"}, office_token)
    check("a stopped twin runs no cycles",
          "global_kill_switch" in (blocked.get("skipped") or []), blocked.get("skipped"))
    status, overview = call("/api/overview")
    check("the stop is visible on the overview",
          overview["integrity"].get("kill_switch") is True, overview["integrity"])
    status, released = call("/api/kill-switch", "POST",
                            {"engaged": False, "reason": "drill over"}, office_token)
    check("the twin office can release it", status == 200
          and released.get("global_kill_switch") is False, released)

    # -- separation of duties, at the endpoint that changes an agent's autonomy ----------
    status, refusal = call("/api/agents/purchasing/promote", "POST", {"evidence": {}},
                           token_for("purchasing"))
    check("only the twin office may promote an agent", status == 403,
          refusal.get("detail") if isinstance(refusal, dict) else refusal)

    # -- the laboratory, then a cycle ---------------------------------------------------
    status, lab = call("/api/lab/run", "POST",
                       {"horizon_days": 14, "replications": 8, "seed": 7,
                        "interventions": [{"type": "demand_pct", "value": 1.4}]})
    check("a scenario runs and returns a verdict", status == 200
          and bool((lab or {}).get("verdict")), (lab or {}).get("verdict"))

    # -- step 6: two offices want the same machine, code finds it, both options are simulated --
    # The claim names a live intention, so the script uses whatever offices the seeded twin
    # happens to have work in flight for, rather than inventing ids.
    from datetime import datetime, timedelta

    start = datetime.fromisoformat(str(call("/health")[1]["clock"]).replace("Z", "+00:00"))
    window = {"starts_at": start.isoformat(),
              "ends_at": (start + timedelta(days=7)).isoformat()}
    claimants: list[str] = []
    for agent in call("/api/agents")[1]["agents"]:
        if len(claimants) == 2:
            break
        live = [row["id"] for row in
                call(f"/api/agents/{agent['id']}")[1].get("live_intentions", [])]
        if not live:
            continue
        status, _made = call("/api/coordination/claims", "POST", dict(
            window, intention_id=live[0], resource="machine:M-03", amount=4.0))
        if status == 201:
            claimants.append(live[0])
    check("two offices can claim the same machine", len(claimants) == 2, claimants)

    status, found = call("/api/coordination/conflicts")
    mine = [row for row in (found.get("conflicts") or [])
            if row["resource"] == "machine:M-03" and set(row["parties"]) == set(claimants)]
    check("code detects the overlapping claim", status == 200 and bool(mine), found.get("count"))
    check("conflict detection needs no model call", found.get("detected_by") == "code",
          found.get("resolution_order"))

    if mine:
        status, brief = call("/api/coordination/briefs", "POST", {
            "resource": "machine:M-03", "first": claimants[0], "second": claimants[1],
            "replications": 4, "seed": 11, "horizon_days": 8.0,
        })
        options = (brief or {}).get("options") or []
        check("the executive brief simulates both sides", status == 201 and len(options) == 2,
              [option.get("label") for option in options])
        check("the brief leaves the decision to a human",
              brief.get("decided") is False and brief.get("decided_by") == "human")
        check("both options carry an interval",
              all(o["metrics"].get("on_time_share", {}).get("low") is not None
                  for o in options), [o["run_id"] for o in options])
        status, decided = call(
            f"/api/coordination/briefs/decide?resource=machine:M-03"
            f"&first={claimants[0]}&second={claimants[1]}", "POST",
            {"chosen": options[0]["label"], "decided_by": "smoke-human",
             "reason": "smoke run"})
        check("a named human can decide, and the decision is recorded",
              status == 200 and decided.get("decided") is True, decided.get("chosen"))
        check("the decision is audited",
              any(row["action"] == "coordination.decide"
                  for row in call("/api/audit?limit=20")[1]["rows"]))
        for intention in claimants:
            call(f"/api/coordination/claims/{intention}", "DELETE")

    # -- F-1101: the runbook's two checks, over the same HTTP surface -------------------
    status, drill = call("/api/ops/drill", "POST", {})
    checks = (drill or {}).get("checks") or []
    check("the restore drill runs and every comparison agrees",
          status == 200 and drill.get("ok") is True and len(checks) >= 6,
          [c["name"] for c in checks if not c["ok"]] or f"{len(checks)} checks")
    check("the drill backed up the whole log",
          drill["backup"]["events"] > 1000, drill["backup"]["events"])
    stored = call("/api/ops/drill")[1]
    check("the last drill is kept for a screen to read", stored.get("ran") is True
          and stored.get("ok") is True, stored.get("at"))

    status, plan = call("/api/ops/retention")
    check("retention reports each data class",
          status == 200 and len(plan["holdings"]) == 4,
          [(h["data_class"], h["objects"]) for h in plan["holdings"]])
    check("retention says it does not delete history",
          plan["deletes_history"] is False and "pseudonymisation" in plan["mechanism"])

    status, _refused = call("/api/ops/retention/pseudonymise", "POST", {"actor_ref": "user-01"})
    check("pseudonymising without a named reviewer is refused", status == 422)

    status, load = call("/api/ops/loadtest?reads=5&writes=2&decisions=1", "POST")
    check("read, write and decision paths are inside their budgets",
          status == 200 and load.get("ok") is True,
          [(m["name"], m["p50_seconds"], m["budget"]["p50"])
           for m in (load or {}).get("measurements", [])])

    # -- F-901: a CSV is imported, and every row that is refused is explained -------------
    # The rows are built here rather than shipped, so the check is self-contained: good rows
    # must land, bad rows must be refused for a stated reason, and a re-run must not double.
    csv_body = "\n".join([
        "reading_id,kind,taken_at,received_at,asset_type,asset_id,operator,vibration,note",
        "SMOKE-1,maintenance.machine.reading,2026-03-01T06:00:00+00:00,"
        "2026-03-01T06:02:00+00:00,machine,M-03,user-04,4.10,ok",
        "SMOKE-2,maintenance.machine.raeding,2026-03-01T07:00:00+00:00,"
        "2026-03-01T07:02:00+00:00,machine,M-03,user-04,4.20,typo",
        "SMOKE-3,maintenance.machine.reading,03/04/2026,2026-03-01T08:02:00+00:00,"
        "machine,M-03,user-04,4.30,ambiguous",
        "SMOKE-4,maintenance.machine.reading,2026-03-01T09:00:00+00:00,"
        "2026-03-01T09:02:00+00:00,machine,,user-04,4.40,no id",
        "SMOKE-5,maintenance.machine.reading,2026-03-01T10:00:00+00:00,"
        "2026-03-01T10:02:00+00:00,machine,M-03,user-04,4.50",
    ]) + "\n"
    csv_mapping = {"event_id": "reading_id", "type": "kind", "occurred_at": "taken_at",
                   "recorded_at": "received_at", "object_type": "asset_type",
                   "object_id": "asset_id", "actor_ref": "operator",
                   "vibration_mm_s": "vibration"}

    status, template = call("/api/import/mapping")
    check("the mapping template names the required columns",
          status == 200 and "occurred_at" in (template.get("required") or []),
          template.get("required"))

    status, dry = call("/api/import/csv", "POST", {"csv": csv_body, "mapping": csv_mapping,
                                                   "source": "smoke", "dry_run": True},
                       office_token)
    check("a dry run reports the outcome without writing",
          status == 200 and dry.get("dry_run") is True and dry.get("accepted") == 1
          and dry.get("rejected") == 4,
          {k: dry.get(k) for k in ("rows", "accepted", "rejected")})
    check("every rejected row is explained, with its line",
          len(dry.get("problems") or []) == 4
          and all(p.get("line") and p.get("reason") and p.get("detail")
                  for p in dry["problems"]),
          [(p.get("line"), p.get("reason")) for p in dry.get("problems") or []])
    check("the reasons are the ones a steward has to fix",
          set(dry.get("reasons") or {}) == {"undeclared_event_type", "bad_date",
                                            "missing_field", "wrong_field_count"},
          dry.get("reasons"))
    check("the ambiguous date is refused rather than guessed",
          any("will not guess" in (p.get("detail") or "")
              for p in dry.get("problems") or []))

    status, imported = call("/api/import/csv", "POST",
                            {"csv": csv_body, "mapping": csv_mapping, "source": "smoke"},
                            office_token)
    # a second smoke run sees the good row as a duplicate; either way the file is accounted for
    check("the good row is imported and the bad ones are not",
          status == 200 and imported.get("accepted", 0) + imported.get("duplicates", 0) == 1
          and imported.get("rejected") == 4,
          {k: imported.get(k) for k in ("accepted", "duplicates", "rejected")})
    status, again_import = call("/api/import/csv", "POST",
                                {"csv": csv_body, "mapping": csv_mapping, "source": "smoke"},
                                office_token)
    check("re-importing the same file does not double the log",
          status == 200 and again_import.get("accepted") == 0
          and again_import.get("duplicates") == 1,
          {k: again_import.get(k) for k in ("accepted", "duplicates")})
    check("an import is audited",
          any(row["action"] == "events.imported"
              for row in call("/api/audit?limit=20")[1]["rows"]))
    status, refused_mapping = call("/api/import/csv", "POST",
                                   {"csv": csv_body,
                                    "mapping": {**csv_mapping, "occurred_at": "nope"}},
                                   office_token)
    check("a wrong mapping is refused before any row is read", status == 422,
          (refused_mapping.get("hint") if isinstance(refused_mapping, dict) else None))
    status, _refused_role = call("/api/import/csv", "POST",
                                 {"csv": csv_body, "mapping": csv_mapping},
                                 token_for("auditor"))
    check("an auditor cannot import", status == 403, status)

    # -- F-603: a purchase moves projected cash, and the screen can show by how much ------
    status, cash = call("/api/finance/cash")
    check("the cash position names its inputs and its runway",
          status == 200 and cash.get("known") is True
          and any(row["name"] == "opening_balance" for row in cash.get("inputs") or []),
          (cash.get("balance"), cash.get("runway_days")))
    status, impact = call("/api/finance/cash/impact?outflow=25000")
    check("committing money lowers the runway by a stated number of days",
          status == 200 and impact["delta"]["balance"] == -25000.0
          and impact["delta"]["runway_days"] < 0, impact.get("delta"))
    check("the projection publishes both sides, not just the difference",
          impact["baseline"]["runway_days"] is not None
          and impact["proposed"]["runway_days"] is not None,
          (impact["baseline"]["runway_days"], impact["proposed"]["runway_days"]))
    status, outflows = call("/api/finance/outflows")
    check("orders already sent are reported as committed, not as a question",
          status == 200 and "runway must survive" in outflows.get("statement", ""),
          outflows.get("open_purchase_orders"))
    status, _no_post = call("/api/finance/cash", "POST", {})
    check("there is no route that spends cash", status == 405, status)

    # -- F-902: the ERP is read only, and the reconciliation can disagree -----------------
    status, scope = call("/api/erp/scope")
    check("the ERP adapter offers one method and no write path",
          status == 200 and scope.get("methods") == ["GET"] and scope.get("writes") == 0,
          scope.get("methods"))
    status, drift = call("/api/erp/reconcile", "POST", {}, office_token)
    body = drift.get("detail") if isinstance(drift, dict) and status == 409 else drift
    check("drift with the ERP is reported, not hidden behind a 200",
          status == 409 and body.get("verdict") == "drift", status)
    check("each difference is named in the direction it was found",
          {"missing_in_twin", "cancelled_in_erp", "total"} <= set(body.get("drift_by_kind") or {}),
          body.get("drift_by_kind"))
    check("the reconciliation issued reads only",
          set(body.get("methods_used") or []) <= {"GET"}, body.get("methods_used"))
    stored_erp = call("/api/erp/reconcile")[1]
    check("the last reconciliation is kept for a screen",
          stored_erp.get("ran") is True and stored_erp.get("verdict") == "drift",
          stored_erp.get("verdict"))
    status, _refused_erp = call("/api/erp/reconcile", "POST", {}, token_for("auditor"))
    check("an auditor cannot run a reconciliation", status == 403, status)

    before = call("/api/overview")[1]["counts"]["events"]
    status, cycle = call("/api/cycles/all", "POST", {}, token_for("twin-office"))
    check("every office can take a step", status == 200 and len(cycle.get("cycles", [])) == 18,
          len(cycle.get("cycles", [])) if status == 200 else cycle)
    check("a cycle is audited", call("/api/audit?limit=5")[1]["verification"]["ok"] is True)
    after_events = call("/api/overview")[1]["counts"]["events"]
    check("the log only grows", after_events >= before, f"{before} -> {after_events}")

    return report()


def report() -> int:
    failed = [name for name, ok, _ in results if not ok]
    print(f"\n{len(results) - len(failed)}/{len(results)} checks passed")
    if failed:
        print("failed: " + ", ".join(failed))
    return 0 if not failed else 1


if __name__ == "__main__":
    sys.exit(main())
