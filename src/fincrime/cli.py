"""Command line entry point.

uv run fincrime generate [--size small|full] [--seed 42]   build the synthetic data + golden set
uv run fincrime users                                        list the mock users
uv run fincrime token USR-003                                print an access token for a mock user
uv run fincrime serve [--port 8000]                          start the API
uv run fincrime verify-audit                                 check the audit log hash chain
uv run fincrime investigate CASE-00001                       Day 3: the 3 specialists in a fixed order
uv run fincrime run CASE-00001 [--fresh] [--resume]          Day 4: Supervisor graph, step-by-step output
uv run fincrime decide CASE-00001 approve --reason "..."     answer the human approval pause
uv run fincrime dead-letters                                 cases that need manual investigation
"""

from __future__ import annotations

import argparse
import json
import sys

from sqlalchemy import select

from fincrime.config import get_settings


def _users() -> list[dict]:
    from fincrime.db.models import User
    from fincrime.db.session import session_scope

    for db in session_scope(get_settings().db_url()):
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
    elif args.cmd == "dead-letters":
        return _dead_letters()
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
        decision = {"decision": args.decision, "reason": args.reason}
        res = run_case(args.case_id, ctx, "decide", decision=decision, on_event=_print_event)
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
