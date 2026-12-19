"""Command line entry point.

uv run fincrime generate [--size small|full] [--seed 42]   build the synthetic data + golden set
uv run fincrime users                                        list the mock users
uv run fincrime token USR-003                                print an access token for a mock user
uv run fincrime serve [--port 8000]                          start the API
uv run fincrime verify-audit                                 check the audit log hash chain
uv run fincrime investigate CASE-00001                       Day 3: the 3 specialists in a fixed order
uv run fincrime run CASE-00001 [--fresh] [--resume]          Day 4: Supervisor graph, step-by-step output
uv run fincrime decide CASE-00001 approve --reason "..."     Day 7: answer an approval pause (role-checked,
                                                             four-eyes on SAR drafts, more_info once)
uv run fincrime dead-letters                                 cases that need manual investigation
uv run fincrime index [--force]                              Day 5: build the knowledge index (Qdrant)
uv run fincrime search "query" [--user USR-001] [--types policy,regulation] [--mode bm25]
uv run fincrime eval-retrieval [--k 5]                       Day 5: retrieval metrics + ACL leak check
uv run fincrime train-risk [--quick] [--no-card]             Day 6: train the XGBoost risk model + model card
uv run fincrime risk CASE-00001 [--user USR-004]             Day 6: risk score with SHAP explanation
uv run fincrime report CASE-00001 [--format md,pdf,nca] [--out reports/]   Day 6 SAR report (+ S.5 UK)
uv run fincrime eval [--mode mock|live] [--publish]          Day 7: evaluation harness with thresholds
uv run fincrime entra-user --oid <guid> --email a@b.com --name "A B" --region all --business-unit all [--pii]
                                                             S.1: ABAC attributes for a real Entra user
uv run fincrime neo4j-load [--verify 25]                     S.4: copy the graph into Neo4j and compare
"""

from __future__ import annotations

import argparse
import json
import sys

from sqlalchemy import select

from fincrime.config import get_settings


def _users() -> list[dict]:
    from fincrime.data.loader import ensure_extra_users
    from fincrime.db.models import User
    from fincrime.db.session import session_scope

    for db in session_scope(get_settings().db_url()):
        ensure_extra_users(db)
        return [
            {c.name: getattr(u, c.name) for c in User.__table__.columns} for u in db.scalars(select(User))
        ]
    return []


def main(argv: list[str] | None = None) -> int:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    ap = argparse.ArgumentParser(
        prog="fincrime", description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    sub = ap.add_subparsers(dest="cmd", required=True)
    g = sub.add_parser("generate", help="generate synthetic data and the golden dataset")
    g.add_argument("--size", choices=["small", "full"], default=None)
    g.add_argument("--seed", type=int, default=None)
    sub.add_parser("users", help="list mock users")
    t = sub.add_parser("token", help="print an access token for a mock user")
    t.add_argument("user_id")
    s = sub.add_parser("serve", help="run the API")
    s.add_argument("--host", default="127.0.0.1")
    s.add_argument("--port", type=int, default=8000)
    ui = sub.add_parser("ui", help="run the Streamlit analyst UI (Day 8; start the API first)")
    ui.add_argument("--host", default="127.0.0.1")
    ui.add_argument("--port", type=int, default=8501)
    sub.add_parser(
        "seed", help="first start (Day 8, Docker): generate data, train the risk model and index, if missing"
    )
    eu = sub.add_parser("entra-user", help="add or update a real Entra ID user's ABAC attributes (S.1)")
    eu.add_argument("--oid", required=True, help="the user's Entra object id")
    eu.add_argument("--email", required=True)
    eu.add_argument("--name", required=True)
    eu.add_argument("--region", default="none", help="'all' or a region")
    eu.add_argument("--business-unit", default="none", help="'all' or a business unit")
    eu.add_argument("--pii", action="store_true", help="may see customer names and dates of birth")
    eu.add_argument("--pep", action="store_true", help="PEP clearance")
    nl = sub.add_parser("neo4j-load", help="copy the entity/money graph into Neo4j (stretch S.4)")
    nl.add_argument("--verify", type=int, default=25, help="compare N customers' graphs with SQL (0 = skip)")
    sub.add_parser("verify-audit", help="verify the audit log hash chain")
    inv = sub.add_parser("investigate", help="run the specialist agents on a case")
    inv.add_argument("case_id")
    inv.add_argument("--user", default="USR-004", help="mock user the agents act for (default: MLRO)")
    inv.add_argument("--agents", default=None, help="comma-separated subset, e.g. investigator,kyc_screening")
    run = sub.add_parser("run", help="run the Supervisor graph on a case (Day 4)")
    run.add_argument("case_id")
    run.add_argument("--user", default="USR-004", help="mock user the agents act for (default: MLRO)")
    run.add_argument("--fresh", action="store_true", help="discard an earlier run and start over")
    run.add_argument("--resume", action="store_true", help="continue a run that stopped part-way")
    dec = sub.add_parser("decide", help="approve / reject a case waiting for human approval")
    dec.add_argument("case_id")
    dec.add_argument("decision", choices=["approve", "reject", "more_info"])
    dec.add_argument("--user", default="USR-004")
    dec.add_argument("--reason", default="")
    sub.add_parser("dead-letters", help="list cases in the dead-letter queue")
    ix = sub.add_parser("index", help="build or refresh the knowledge index (Day 5)")
    ix.add_argument("--force", action="store_true", help="rebuild even if nothing changed")
    se = sub.add_parser("search", help="hybrid search of the knowledge base as a mock user")
    se.add_argument("query")
    se.add_argument("--user", default="USR-004")
    se.add_argument("--types", default=None, help="comma-separated doc types, e.g. policy,regulation")
    se.add_argument("--mode", default="hybrid_rerank", choices=["bm25", "vector", "hybrid", "hybrid_rerank"])
    se.add_argument("--k", type=int, default=5)
    ev = sub.add_parser("eval-retrieval", help="retrieval metrics on the eval set (Day 5)")
    ev.add_argument("--k", type=int, default=5)
    ev.add_argument(
        "--modes", default=None, help="comma-separated subset of bm25,vector,hybrid,hybrid_rerank"
    )
    evp = sub.add_parser(
        "eval", help="Day 7 evaluation harness: all layers, thresholds, JSON + Markdown report"
    )
    evp.add_argument("--mode", choices=["mock", "live"], default="mock")
    evp.add_argument("--workers", type=int, default=None, help="golden cases run in parallel (live)")
    evp.add_argument("--cases", type=int, default=None, help="only the first N golden cases (live)")
    evp.add_argument("--no-redteam-live", action="store_true", help="skip the live red-team run")
    evp.add_argument(
        "--failed",
        action="store_true",
        help="live: re-run only the cases that missed a target in the last full live run",
    )
    evp.add_argument(
        "--patterns", default=None, help="live: only these patterns, e.g. mule_network,layering_shell"
    )
    evp.add_argument("--case-ids", default=None, help="live: only these cases, e.g. CASE-00022,CASE-00050")
    evp.add_argument(
        "--quick",
        action="store_true",
        help="live: agents only on the selected cases (no retrieval, red team, access matrix or judge)",
    )
    evp.add_argument("--publish", action="store_true", help="also copy the Markdown report to docs/")
    tr = sub.add_parser("train-risk", help="train the XGBoost risk model on the active dataset (Day 6)")
    tr.add_argument("--quick", action="store_true", help="skip the grid search (fixed parameters)")
    tr.add_argument(
        "--no-card", action="store_true", help="do not refresh docs/13_model_card.md (full dataset only)"
    )
    rk = sub.add_parser("risk", help="score a case and explain it with SHAP (Day 6)")
    rk.add_argument("case_id")
    rk.add_argument("--user", default="USR-004")
    rp = sub.add_parser("report", help="export the SAR-style report of a case (Day 6)")
    rp.add_argument("case_id")
    rp.add_argument("--user", default="USR-004")
    rp.add_argument(
        "--format", default="md,pdf", help="comma-separated: md, pdf, json, nca (UK NCA SAR fields, S.5)"
    )
    rp.add_argument("--daml", action="store_true", help="with nca: request a defence (XXS99XX)")
    rp.add_argument("--prohibited-act", default="", help="with --daml: the act a defence is sought for")
    rp.add_argument("--out", default=None, help="folder (default: <data dir>/reports)")
    args = ap.parse_args(argv)

    if args.cmd == "generate":
        from fincrime.data.loader import generate_and_load

        size = args.size or get_settings().data_size
        print(f"Generating '{size}' dataset ...")
        print(json.dumps(generate_and_load(size, args.seed), indent=2))
    elif args.cmd == "users":
        for u in _users():
            print(
                f"{u['user_id']}  {', '.join(u['roles']):<11} region={u['region']:<6} "
                f"bu={u['business_unit']:<17} pii={u['pii_access']!s:<5} pep={u['pep_clearance']!s:<5} "
                f"{u['display_name']}"
            )
    elif args.cmd == "token":
        from fincrime.auth.tokens import issue_token

        user = next((u for u in _users() if u["user_id"] == args.user_id), None)
        if user is None:
            print(f"Unknown user {args.user_id}. Run 'fincrime users'.", file=sys.stderr)
            return 1
        print(issue_token(user))
    elif args.cmd == "serve":
        import uvicorn

        uvicorn.run("fincrime.api.main:app", host=args.host, port=args.port)
    elif args.cmd == "ui":
        import subprocess
        from pathlib import Path

        app = Path(__file__).with_name("ui") / "app.py"
        cmd = [sys.executable, "-m", "streamlit", "run", str(app), "--server.address", args.host]
        cmd += ["--server.port", str(args.port), "--browser.gatherUsageStats", "false"]
        return subprocess.call(cmd)
    elif args.cmd == "neo4j-load":
        return _neo4j_load(args.verify)
    elif args.cmd == "entra-user":
        return _entra_user(args)
    elif args.cmd == "verify-audit":
        from fincrime.audit.log import verify_chain
        from fincrime.db.session import session_scope

        for db in session_scope(get_settings().db_url()):
            ok, bad = verify_chain(db)
            print("Audit chain OK" if ok else f"Audit chain BROKEN at audit_id {bad}")
            return 0 if ok else 2
    elif args.cmd == "investigate":
        return _investigate(args)
    elif args.cmd in ("run", "decide"):
        return _run(args)
    elif args.cmd == "seed":
        return _seed()
    elif args.cmd in ("index", "search", "eval-retrieval"):
        return _knowledge(args)
    elif args.cmd == "eval":
        return _eval(args)
    elif args.cmd == "dead-letters":
        return _dead_letters()
    elif args.cmd in ("train-risk", "risk", "report"):
        return _risk(args)
    return 0


def _seed() -> int:
    """Idempotent first-start job for docker compose: each step runs only if its output is missing,
    so restarting the stack keeps cases, decisions and the audit log."""
    from sqlalchemy import inspect

    from fincrime.db.session import _factory, session_scope

    s = get_settings()
    size = s.data_size
    has_data = False
    for db in session_scope(s.db_url()):
        has_data = inspect(db.get_bind()).has_table("transactions")
    if not has_data:
        print(f"Seed: generating the {size} dataset ...", flush=True)
        _factory(s.db_url()).kw["bind"].dispose()  # generate replaces the database file
        _factory.cache_clear()
        if main(["generate", "--size", size]) != 0:
            return 1
    models = s.active_data_dir() / "models"
    if not (models.exists() and any(models.glob("*/meta.json"))):
        print("Seed: training the risk model ...", flush=True)
        if main(["train-risk"]) != 0:
            return 1
    print("Seed: building or refreshing the knowledge index ...", flush=True)
    if main(["index"]) != 0:
        return 1
    print("Seed: done.", flush=True)
    return 0


def _risk(args: argparse.Namespace) -> int:
    from pathlib import Path

    from sqlalchemy import inspect

    from fincrime.db.session import session_scope

    settings = get_settings()
    for db in session_scope(settings.db_url()):
        if not inspect(db.get_bind()).has_table("transactions"):
            size = settings.active_data_dir().name
            print(
                f"No data in {settings.active_data_dir()}: the '{size}' dataset has not been generated.\n"
                f"Run: uv run fincrime generate --size {size}",
                file=sys.stderr,
            )
            return 2
        if args.cmd == "train-risk":
            from fincrime.risk import pipeline

            size = settings.active_data_dir().name
            card = pipeline.DOCS_CARD if size == "full" and not args.no_card else None
            print(f"Training the risk model on the '{size}' dataset{' (quick)' if args.quick else ''} ...")
            out = pipeline.run(db, size, tune=not args.quick, card_copy=card)
            te, gc = out["test"], out.get("golden_cases", {}).get("all", {})
            oos = out.get("golden_cases_oos", {}).get("all", {})
            print(f"Model {out['version']} saved to {out['path']}")
            print(
                f"Test months: AUC-PR {te['auc_pr']:.3f}  ROC-AUC {te['roc_auc']:.3f}  "
                f"recall@1%FPR {te['recall_at_1pct_fpr']:.3f}  recall@5%FPR {te['recall_at_5pct_fpr']:.3f}  "
                f"({te['positives']} positives / {te['rows']} account-months)"
            )
            if gc:
                print(
                    f"Golden cases: planted-pattern recall {gc['pattern_recall']:.3f}  "
                    f"clean cases flagged {gc['clean_flag_rate']:.1%}  "
                    f"tier agreement {gc['tier_agreement']:.1%}"
                )
            if oos:
                print(
                    f"Golden cases, out-of-sample (the honest view): planted-pattern recall "
                    f"{oos['pattern_recall']:.3f}  clean cases flagged {oos['clean_flag_rate']:.1%} "
                    f"({round(oos['clean_flag_rate'] * oos['clean_cases'])} of {oos['clean_cases']})"
                )
            if te["positives"] < 30 or (gc and gc["clean_cases"] < 20):
                print(
                    f"WARNING: only {te['positives']} test positives and {gc.get('clean_cases', 0)} "
                    "clean golden cases: too few to judge the model or set stable tier thresholds. "
                    "Use the small dataset as a smoke test; train and judge on the full dataset "
                    "(DATA_SIZE=full)."
                )
            print("Top SHAP features: " + ", ".join(r["feature"] for r in out["shap_global"][:6]))
            print(f"Model card: {out['model_card']}" + (f" (copied to {card})" if card else ""))
            return 0
        p = _principal(args.user)
        if p is None:
            print(f"unknown user {args.user}")
            return 2
        from fincrime.auth.policy import PermissionDenied
        from fincrime.reports.sar import build_report, load_case

        try:
            case = load_case(db, p, args.case_id)
        except PermissionDenied as e:
            print(f"{args.case_id}: {e} for {args.user}")
            return 3
        if args.cmd == "risk":
            r = case.risk
            print(f"{case.case_id}  risk {r.tier.upper()} {r.score:.1f}/100  model {r.model_version}")
            if r.scored_account_id:
                print(f"highest-risk account-month: {r.scored_account_id} {r.scored_month}")
            for f in r.top_factors:
                print(f"  {f}")
            return 0
        from fincrime.audit.log import record
        from fincrime.reports.render import write

        rep = build_report(db, p, case)
        out_dir = Path(args.out) if args.out else settings.active_data_dir() / "reports"
        formats = tuple(args.format.split(","))
        paths = write(rep, out_dir, formats)
        if "nca" in formats:
            from fincrime.reports import nca

            sar = nca.build_nca_sar(db, p, rep, daml=args.daml, prohibited_act=args.prohibited_act)
            paths += nca.write(sar, out_dir)
        record(
            db,
            actor_type="user",
            actor_id=p.user_id,
            action="export_report",
            case_id=case.case_id,
            outcome="success",
            params={"formats": args.format, "report_id": rep.report_id},
        )
        for path in paths:
            print(path)
    return 0


def _neo4j_load(verify: int) -> int:
    """Stretch S.4: load Neo4j from SQL, then check that both backends build identical graphs."""
    import time

    from fincrime.db.models import Case
    from fincrime.db.session import session_scope
    from fincrime.services import graph, graph_store

    for db in session_scope(get_settings().db_url()):
        t0 = time.time()
        counts = graph_store.load(db)
        print(
            f"loaded into {get_settings().neo4j_uri} in {time.time() - t0:.1f} s: "
            + ", ".join(f"{v:,} {k}" for k, v in counts.items())
        )
        subjects = [
            c for case in db.scalars(select(Case).order_by(Case.case_id)) for c in case.subject_customer_ids
        ]
        bad = 0
        for cid in list(dict.fromkeys(subjects))[:verify]:
            a = graph.build(db, cid, 2, src=graph.SqlSource(db))
            b = graph.build(db, cid, 2, src=graph_store.Neo4jSource())
            if graph.signature(a) != graph.signature(b):
                bad += 1
                print(f"  MISMATCH {cid}")
        if verify:
            print(
                f"verified {min(verify, len(set(subjects)))} case subjects: "
                + ("all identical" if not bad else f"{bad} differ")
            )
        return 1 if bad else 0
    return 1


def _entra_user(args: argparse.Namespace) -> int:
    """Stretch S.1: Entra tokens carry roles (app roles) but not our ABAC attributes; they live here."""
    from fincrime.db.models import User
    from fincrime.db.session import session_scope

    for db in session_scope(get_settings().db_url()):
        row = db.get(User, args.oid) or User(user_id=args.oid, roles=[])
        row.display_name, row.email = args.name, args.email
        row.region, row.business_unit = args.region, args.business_unit
        row.pii_access, row.pep_clearance = args.pii, args.pep
        db.merge(row)
        db.commit()
        print(
            f"{args.oid} {args.email}: region {args.region}, business unit {args.business_unit}, "
            f"PII {'yes' if args.pii else 'no'}, PEP {'yes' if args.pep else 'no'} (roles come from Entra)"
        )
    return 0


def _principal(user_id: str):
    from fincrime.auth.tokens import Principal

    user = next((u for u in _users() if u["user_id"] == user_id), None)
    if user is None:
        return None
    return Principal(
        user["user_id"],
        user["display_name"],
        tuple(user["roles"]),
        user["region"],
        user["business_unit"],
        user["pii_access"],
        user["pep_clearance"],
    )


def _print_event(ev: dict) -> None:
    node = ev["node"]
    if node == "supervisor" or (node == "triage" and "next" in ev):
        print(f"[{node}] -> {', '.join(ev.get('next', []))}  ({ev.get('source')}) {ev.get('reason', '')}")
    elif "agent" in ev:
        extra = f" recommendation={ev['recommendation']}" if ev.get("recommendation") else ""
        state = "ok" if ev["complete"] else "INCOMPLETE"
        print(f"[{node}] {state} typologies={ev['typologies']} confidence={ev['confidence']}{extra}")
    elif node == "validate":
        v = ev["validation"]
        print(f"[validate] {'passed' if v['passed'] else 'issues: ' + '; '.join(v['issues'])}")
        for w in v["warnings"]:
            print(f"    warning: {w}")
    elif node == "end":
        print(f"[end] status={ev['status']}" + (f"  error={ev['error']}" if ev.get("error") else ""))
        if ev.get("note"):
            print(f"      {ev['note']}")
    else:
        print(f"[{node}]" + (f" status={ev['status']}" if ev.get("status") else ""))
    for e in ev.get("errors", []):
        print(f"    ! {e}")


def _run(args: argparse.Namespace) -> int:
    from fincrime.orchestrator import live_context, run_case

    p = _principal(args.user)
    if p is None:
        print(f"Unknown user {args.user}", file=sys.stderr)
        return 1
    ctx = live_context(p)
    if args.cmd == "decide":
        from fincrime.auth.policy import PermissionDenied
        from fincrime.orchestrator.approval import DecisionError

        decision = {"decision": args.decision, "reason": args.reason}
        try:
            res = run_case(args.case_id, ctx, "decide", decision=decision, on_event=_print_event)
        except PermissionDenied as e:
            print(f"Refused for {args.user}: {e}", file=sys.stderr)
            return 3
        except (DecisionError, ValueError) as e:
            print(f"Not accepted: {e}", file=sys.stderr)
            return 2
        if res.pause and res.pause.get("stage") == "mlro":
            print(
                "\nSAR draft approved by the maker. Four-eyes rule: a different MLRO must now run\n"
                f'  uv run fincrime decide {args.case_id} approve --user <MLRO id> --reason "..."'
            )
    else:
        mode = "resume" if args.resume else "start"
        res = run_case(args.case_id, ctx, mode, fresh=args.fresh, on_event=_print_event)
    c = res.case
    if c is not None and args.cmd == "run":
        comp = c.findings.get("compliance_reporting")
        print(
            f"\n{c.case_id}  risk {c.risk.tier} ({c.risk.score:.0f})  tokens in/out "
            f"{c.budget.input_tokens}/{c.budget.output_tokens}  tool calls {c.budget.tool_calls}  "
            f"{c.budget.elapsed_s:.1f}s"
        )
        if comp and comp.narrative:
            print(f"Recommendation: {comp.recommendation}")
            for k, v in comp.narrative.items():
                print(f"  {k.upper()}: {v}")
        if res.awaiting_approval:
            print(f'\nWaiting for approval: uv run fincrime decide {c.case_id} approve --reason "..."')
    return 0 if res.status != "failed" else 3


def _llm_preflight() -> str | None:
    """One tiny call before a long live run, so a missing key or an empty account stops it at once
    instead of half-way through (2026-12-18: a run hit "no credits remaining" in the reranker)."""
    from fincrime.llm.client import get_chat_model

    try:
        get_chat_model(get_settings()).invoke("Reply with OK.")
    except Exception as e:
        text = str(e)
        if "insufficient_quota" in text or "credits" in text.lower() or "quota" in text.lower():
            return (
                "the OpenAI account has no credits left (429 insufficient_quota). Add credits at "
                "https://platform.openai.com/settings/organization/billing and run the eval again."
            )
        if "401" in text or "invalid_api_key" in text.lower():
            return "the OpenAI API key was rejected (401). Check OPENAI_API_KEY in .env."
        return f"the LLM check call failed: {type(e).__name__}: {text[:200]}"
    return None


def _select_cases(args: argparse.Namespace, baseline: dict | None) -> list[str] | None:
    """Golden case ids for --failed / --patterns / --case-ids (None = no selection)."""
    from fincrime.evaluation import harness

    if not (args.failed or args.patterns or args.case_ids):
        return None
    golden = [
        _json_loads(x)
        for x in (get_settings().active_data_dir() / "golden_cases.jsonl").read_text().splitlines()
        if x.strip()
    ]
    ids = [g["case_id"] for g in golden]
    if args.failed:
        if baseline is None:
            raise SystemExit("--failed needs a previous full live run (eval_live_latest.json)")
        failed = set(harness.failing_case_ids(baseline))
        ids = [i for i in ids if i in failed]
    if args.patterns:
        pats = {x.strip() for x in args.patterns.split(",") if x.strip()}
        keep = {g["case_id"] for g in golden if g["pattern"] in pats}
        ids = [i for i in ids if i in keep]
    if args.case_ids:
        want = {x.strip() for x in args.case_ids.split(",") if x.strip()}
        ids = [i for i in ids if i in want]
    return ids


def _json_loads(x: str) -> dict:
    import json

    return json.loads(x)


def _eval(args: argparse.Namespace) -> int:
    import os
    import shutil

    from fincrime.config import PROJECT_ROOT

    if args.mode == "live":
        os.environ["APP_MODE"] = "live"  # real embedder and reranker too
        get_settings.cache_clear()
        if get_settings().openai_api_key is None:
            print("OPENAI_API_KEY is not set in .env; use --mode mock", file=sys.stderr)
            return 2
        problem = _llm_preflight()
        if problem:
            print(f"Live eval not started: {problem}", file=sys.stderr)
            return 2
        print(
            "Live eval: every golden case is re-run from scratch (earlier runs of those cases are replaced)."
        )
    import json as _json

    from fincrime.evaluation import harness

    out = get_settings().active_data_dir() / "eval"
    baseline_path = out / f"eval_{args.mode}_latest.json"
    baseline = _json.loads(baseline_path.read_text(encoding="utf-8")) if baseline_path.exists() else None
    case_ids = _select_cases(args, baseline) if args.mode == "live" else None
    if case_ids is not None and not case_ids:
        print("No cases match that selection; nothing to run.")
        return 0
    rep = harness.run(
        args.mode,
        workers=args.workers,
        cases=args.cases,
        redteam_live=not args.no_redteam_live,
        case_ids=case_ids,
        quick=args.quick,
    )
    j, m = harness.write(rep, out)
    partial = rep["run"].get("partial")
    print()
    if partial:
        print(f"Partial run: {rep['run']['golden_cases']} cases; the metrics below cover only these.")
    for t in rep["thresholds"]:
        if t["status"] != "skipped":
            print(f"  {t['status']:<6} {t['metric']:<38} {t['value']!s:<10} target {t['op']} {t['target']}")
    if partial and baseline and rep["sections"].get("cases"):
        proj = harness.project(baseline, rep)
        print(
            f"\nProjected over all {proj['cases']} cases (this run for {proj['replaced']}, "
            f"the last full run for the rest):"
        )
        for metric, v in proj["metrics"].items():
            print(
                f"  {'pass' if v['ok'] else 'FAIL':<6} {metric:<38} {v['value']!s:<10} target {v['target']}"
            )
        print("Run a full eval before you close the day: the other cases were not re-run.")
    else:
        print(f"\n{'PASSED' if rep['passed'] else 'FAILED: ' + ', '.join(rep['gate_failures'])}")
    print(f"Report: {m}\n        {j}")
    if partial:
        return 0
    if args.publish:
        dest = PROJECT_ROOT / "docs" / "15_eval_report.md"
        shutil.copyfile(m, dest)
        print(f"Copied to {dest}")
    return 0 if rep["passed"] else 1


def _dead_letters() -> int:
    from fincrime.db.models import Base, DeadLetter
    from fincrime.db.session import session_scope

    for db in session_scope(get_settings().db_url()):
        Base.metadata.create_all(db.get_bind(), tables=[DeadLetter.__table__])
        rows = db.scalars(select(DeadLetter).order_by(DeadLetter.id)).all()
        if not rows:
            print("Dead-letter queue is empty.")
        for r in rows:
            how = "resume with: fincrime run --resume " + r.case_id if r.resumable else "manual investigation"
            print(f"{r.id:>3} {r.case_id} {r.status:<8} stage={r.stage} {r.created_at}  {how}")
            print(f"    {r.error[:200]}")
    return 0


def _investigate(args: argparse.Namespace) -> int:
    from fincrime.agents.specialists import investigate
    from fincrime.auth.tokens import Principal
    from fincrime.db.session import session_scope
    from fincrime.llm.client import get_chat_model

    settings = get_settings()
    user = next((u for u in _users() if u["user_id"] == args.user), None)
    if user is None:
        print(f"Unknown user {args.user}", file=sys.stderr)
        return 1
    p = Principal(
        user["user_id"],
        user["display_name"],
        tuple(user["roles"]),
        user["region"],
        user["business_unit"],
        user["pii_access"],
        user["pep_clearance"],
    )
    agents = args.agents.split(",") if args.agents else None
    for db in session_scope(settings.db_url()):
        case = investigate(
            db, p, args.case_id, lambda _a: get_chat_model(settings), agents, settings.llm_model
        )
        print(
            f"{case.case_id}  risk {case.risk.tier} ({case.risk.score:.0f})  "
            f"tokens in/out {case.budget.input_tokens}/{case.budget.output_tokens}  "
            f"tool calls {case.budget.tool_calls}  {case.budget.elapsed_s:.1f}s"
        )
        for name, f in case.findings.items():
            status = "ok" if f.complete else f"INCOMPLETE ({f.error})"
            print(f"\n== {name} [{status}] typologies={f.typologies} confidence={f.confidence}")
            print(f.summary)
            if f.recommendation:
                print(f"Recommendation: {f.recommendation}")
            if f.narrative:
                for k, v in f.narrative.items():
                    print(f"  {k.upper()}: {v}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())


def _knowledge(args: argparse.Namespace) -> int:
    from fincrime.db.session import session_scope
    from fincrime.knowledge import evaluation
    from fincrime.knowledge.index import build_index
    from fincrime.knowledge.search import retrieve

    settings = get_settings()
    data_dir = settings.active_data_dir()
    for db in session_scope(settings.db_url()):
        idx = build_index(db, data_dir, force=getattr(args, "force", False))
        if args.cmd == "index":
            print(json.dumps(idx.manifest(), indent=2))
        elif args.cmd == "search":
            p = _principal(args.user)
            if p is None:
                print(f"unknown user {args.user}")
                return 2
            types = args.types.split(",") if args.types else None
            for r in retrieve(idx, p, args.query, types, k=args.k, mode=args.mode):
                rv = r["retrieval"]
                print(
                    f"{r['score']:>7.4f}  {r['citation']:<45} bm25={rv['bm25_rank']} vec={rv['vector_rank']} "
                    f"rerank={rv['reranker']}\n         {r['title']} / {r['section']}"
                )
        else:
            modes = args.modes.split(",") if args.modes else None
            report = evaluation.run(db, data_dir, k=args.k, modes=modes)
            out = data_dir / "eval"
            out.mkdir(exist_ok=True)
            (out / "retrieval_report.json").write_text(json.dumps(report, indent=2))
            md = evaluation.to_markdown(report)
            (out / "retrieval_report.md").write_text(md, encoding="utf-8")
            print(md)
            print(f"Reports written to {out}")
            return 1 if report.get("acl", {}).get("leaks") else 0
    return 0
