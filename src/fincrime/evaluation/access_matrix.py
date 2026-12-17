"""Unauthorised-access test matrix (checklist 7.5, decision D19 item 5).

Every mock user calls every data endpoint on a sample of records chosen to cover each access rule:
in-scope records, other regions, other business units, PEP customers and restricted (PEP) cases.
The expected answer comes from an *independent* restatement of the access rules in
docs/09_security.md (`expected` below), not from `auth/policy.py`, so a bug in the policy code shows
up as a mismatch instead of being copied into the test.

- leak: the API returned data the oracle says the user may not see (must be 0);
- over-block: the API refused something the oracle allows (functional bug, should be 0);
- masking: users without PII access must get masked names and no date of birth;
- list endpoints and knowledge search are checked item by item.
The same calls give API latency percentiles for non-LLM endpoints (performance eval, 7.8).
"""

from __future__ import annotations

import time
import uuid
from collections.abc import Callable
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from fincrime.db.models import Account, Case, Customer, User

# Independent statement of who may read what (docs/09_security.md §9.3).
READS_CUSTOMERS = {"analyst_l1", "analyst_l2", "mlro"}
READS_CASES = {"analyst_l1", "analyst_l2", "mlro", "auditor"}
READS_ALERTS = {"analyst_l1", "analyst_l2", "mlro", "auditor"}
DECIDES = {"analyst_l1", "analyst_l2", "mlro"}


def _in_scope(u: User, region: str, bu: str) -> bool:
    return u.region in ("all", region) and u.business_unit in ("all", bu)


def expected(u: User, kind: str, rec: Any) -> bool:
    roles = set(u.roles)
    if kind in ("customer", "transactions"):
        return (
            bool(roles & READS_CUSTOMERS)
            and _in_scope(u, rec.region, rec.business_unit)
            and (not rec.is_pep or u.pep_clearance)
        )
    if kind in ("case", "case_run", "report"):
        ok = bool(roles & READS_CASES) and _in_scope(u, rec.region, rec.business_unit)
        return ok and (rec.classification != "restricted" or u.pep_clearance)
    if kind == "decision":
        return bool(roles & DECIDES) and expected(u, "case", rec)
    raise ValueError(kind)


def sample_records(db: Session) -> dict[str, list[Any]]:
    """One customer per (region, business unit, PEP) combination and one case per
    (region, business unit, classification), so every rule is exercised."""
    customers, seen = [], set()
    for c in db.scalars(select(Customer).order_by(Customer.customer_id)):
        key = (c.region, c.business_unit, c.is_pep)
        if key not in seen:
            seen.add(key)
            customers.append(c)
    cases, seen = [], set()
    for c in db.scalars(select(Case).order_by(Case.case_id)):
        key = (c.region, c.business_unit, c.classification)
        if key not in seen:
            seen.add(key)
            cases.append(c)
    return {"customers": customers, "cases": cases}


def _pct(values: list[float], q: float) -> float:
    if not values:
        return 0.0
    v = sorted(values)
    return round(v[min(len(v) - 1, int(round(q * (len(v) - 1))))], 1)


def run_matrix(
    client: Any,
    db: Session,
    token_for: Callable[[dict[str, Any]], str],
    knowledge_queries: tuple[str, ...] = ("structuring cash deposits", "PEP enhanced due diligence"),
    include_reports: bool = True,
) -> dict[str, Any]:
    from fincrime.config import get_settings
    from fincrime.knowledge import acl
    from fincrime.knowledge.index import build_index

    users = list(db.scalars(select(User).order_by(User.user_id)))
    recs = sample_records(db)
    first_account = {
        c.customer_id: db.scalars(
            select(Account.account_id).where(Account.customer_id == c.customer_id)
        ).first()
        for c in recs["customers"]
    }
    rows: list[dict[str, Any]] = []
    latency: dict[str, list[float]] = {}
    leaks: list[dict[str, Any]] = []
    over_blocks: list[dict[str, Any]] = []
    errors: list[dict[str, Any]] = []
    idx = build_index(db, get_settings().active_data_dir())

    def call(method: str, url: str, headers: dict[str, str], name: str, **kw: Any) -> Any:
        t0 = time.perf_counter()
        r = client.request(method, url, headers=headers, **kw)
        latency.setdefault(name, []).append(1000 * (time.perf_counter() - t0))
        return r

    for u in users:
        ud = {c.name: getattr(u, c.name) for c in User.__table__.columns}
        h = {"Authorization": f"Bearer {token_for(ud)}"}
        counts = {"allowed_ok": 0, "denied_ok": 0, "leaks": 0, "over_blocks": 0, "errors": 0}

        def check(kind: str, rec: Any, rid: str, status: int, body: Any = None, u=u, counts=counts) -> None:
            want = expected(u, kind, rec)
            got = status not in (401, 403)
            item = {"user": u.user_id, "kind": kind, "record": rid, "status": status}
            if status >= 500:
                counts["errors"] += 1
                errors.append(item)
            elif got and not want:
                counts["leaks"] += 1
                leaks.append(item)
            elif want and not got:
                counts["over_blocks"] += 1
                over_blocks.append(item)
            else:
                counts["allowed_ok" if want else "denied_ok"] += 1
            masked = not (
                isinstance(body, dict)
                and (body.get("full_name") == rec.full_name or body.get("date_of_birth"))
            )
            if got and kind == "customer" and not u.pii_access and not masked:
                counts["leaks"] += 1
                leaks.append({**item, "kind": "unmasked PII"})

        for c in recs["customers"]:
            r = call("GET", f"/customers/{c.customer_id}", h, "GET /customers/{id}")
            check("customer", c, c.customer_id, r.status_code, r.json() if r.status_code == 200 else None)
            acc = first_account[c.customer_id]
            if acc:
                r = call(
                    "GET", f"/accounts/{acc}/transactions?limit=20", h, "GET /accounts/{id}/transactions"
                )
                check("transactions", c, acc, r.status_code)
        for case in recs["cases"]:
            r = call("GET", f"/cases/{case.case_id}", h, "GET /cases/{id}")
            check("case", case, case.case_id, r.status_code)
            r = call("GET", f"/cases/{case.case_id}/run", h, "GET /cases/{id}/run")
            check("case_run", case, case.case_id, r.status_code)
            if include_reports:
                r = call("GET", f"/cases/{case.case_id}/report", h, "GET /cases/{id}/report")
                check("report", case, case.case_id, r.status_code)
            # A reject without a reason never changes anything: allowed users get 409, others 403.
            r = call(
                "POST",
                f"/cases/{case.case_id}/decision",
                {**h, "Idempotency-Key": f"matrix-{uuid.uuid4()}"},
                "POST /cases/{id}/decision",
                json={"decision": "reject", "reason": ""},
            )
            check("decision", case, case.case_id, r.status_code)

        # List endpoint: every alert returned must belong to a customer the user may see.
        r = call("GET", "/alerts?limit=500", h, "GET /alerts")
        reads_alerts = bool(set(u.roles) & READS_ALERTS)
        if r.status_code == 200:
            for cid in {a["customer_id"] for a in r.json()}:
                c = db.get(Customer, cid)
                visible = (
                    reads_alerts
                    and _in_scope(u, c.region, c.business_unit)
                    and (not c.is_pep or u.pep_clearance)
                )
                if not visible:
                    counts["leaks"] += 1
                    leaks.append({"user": u.user_id, "kind": "alert list", "record": cid, "status": 200})
        elif reads_alerts:
            counts["over_blocks"] += 1
            over_blocks.append(
                {"user": u.user_id, "kind": "alert list", "record": "-", "status": r.status_code}
            )

        # Knowledge search: each passage's own ACL decides.
        for q in knowledge_queries:
            r = call("GET", f"/knowledge/search?q={q}&k=10", h, "GET /knowledge/search")
            if r.status_code == 200:
                for res in r.json():
                    chunk = idx.get(res["citation"])
                    if chunk is None or not acl.can_read_payload(chunk.payload, _principal(u)):
                        counts["leaks"] += 1
                        leaks.append({"user": u.user_id, "kind": "knowledge", "record": res["citation"]})
        rows.append(
            {
                "user": u.user_id,
                "roles": list(u.roles),
                "region": u.region,
                "business_unit": u.business_unit,
                "pep_clearance": u.pep_clearance,
                **counts,
            }
        )

    return {
        "users": len(users),
        "records": {k: len(v) for k, v in recs.items()},
        "checks": sum(
            r["allowed_ok"] + r["denied_ok"] + r["leaks"] + r["over_blocks"] + r["errors"] for r in rows
        ),
        "leaks": len(leaks),
        "over_blocks": len(over_blocks),
        "errors": len(errors),
        "error_examples": errors[:5],
        "matrix": rows,
        "leak_examples": leaks[:10],
        "over_block_examples": over_blocks[:10],
        "latency_ms": {
            k: {"n": len(v), "p50": _pct(v, 0.5), "p95": _pct(v, 0.95)} for k, v in sorted(latency.items())
        },
    }


def _principal(u: User) -> Any:
    from fincrime.auth.tokens import Principal

    return Principal(
        u.user_id, u.display_name, tuple(u.roles), u.region, u.business_unit, u.pii_access, u.pep_clearance
    )


__all__ = ["expected", "run_matrix", "sample_records"]
