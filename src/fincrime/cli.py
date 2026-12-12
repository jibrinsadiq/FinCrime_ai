"""Command line entry point.

uv run fincrime generate [--size small|full] [--seed 42]   build the synthetic data + golden set
uv run fincrime users                                        list the mock users
uv run fincrime token USR-003                                print an access token for a mock user
uv run fincrime serve [--port 8000]                          start the API
uv run fincrime verify-audit                                 check the audit log hash chain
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
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
