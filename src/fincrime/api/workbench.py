"""Day 8 endpoints for the analyst UI (decision D23): dev login, case queue, network graph, audit trail,
satisfaction feedback and the metrics/cost summary.

The Streamlit UI only talks to the API, so every screen goes through the same token validation,
RBAC/ABAC, PII masking and audit as any other client.
"""

from __future__ import annotations

import json
from collections import Counter
from datetime import UTC, datetime
from statistics import median
from typing import Annotated, Any, cast

from fastapi import APIRouter, HTTPException, Query
from pydantic import BaseModel, Field
from sqlalchemy import Table, select
from sqlalchemy.orm import Session

from fincrime.audit.log import record, verify_chain
from fincrime.auth import policy
from fincrime.auth.tokens import Principal, issue_token
from fincrime.config import get_settings
from fincrime.db.models import AuditLog, Base, Case, Customer, Feedback
from fincrime.db.models import User as UserRow

from .main import DB, Denied, User, _audit, _require

router = APIRouter()

AWAITING = ("awaiting_approval", "awaiting_mlro")


# ----------------------------------------------------------------------------- dev login (8.1)
class DevTokenIn(BaseModel):
    user_id: str = Field(pattern=r"^USR-\d{3}$")


def _dev_login_on() -> None:
    if not get_settings().dev_login_enabled:
        # Same answer as a missing route: the switch is off outside local development.
        raise HTTPException(404, "Not Found")


def _user_card(u: UserRow) -> dict[str, Any]:
    return {
        "user_id": u.user_id,
        "display_name": u.display_name,
        "roles": list(u.roles),
        "region": u.region,
        "business_unit": u.business_unit,
        "pii_access": u.pii_access,
        "pep_clearance": u.pep_clearance,
    }


@router.get("/auth/dev-users", tags=["dev login"])
def dev_users(db: DB) -> list[dict[str, Any]]:
    """Mock Entra user picker (D11). Only when AUTH_DEV_LOGIN is on."""
    from fincrime.data.loader import ensure_extra_users

    _dev_login_on()
    ensure_extra_users(db)
    return [_user_card(u) for u in db.scalars(select(UserRow).order_by(UserRow.user_id))]


@router.post("/auth/dev-token", tags=["dev login"])
def dev_token(body: DevTokenIn, db: DB) -> dict[str, Any]:
    """Sign an Entra-shaped access token for a mock user. The private key never leaves the API."""
    _dev_login_on()
    u = db.get(UserRow, body.user_id)
    if u is None:
        raise HTTPException(404, "unknown user")
    s = get_settings()
    token = issue_token(_user_card(u) | {"email": u.email})
    record(db, actor_type="user", actor_id=u.user_id, action="dev_login", outcome="success")
    return {"access_token": token, "token_type": "Bearer", "expires_in": 60 * s.token_lifetime_minutes}


# ----------------------------------------------------------------------------- case queue (8.2)
def _summary(row: Case, users: dict[str, str]) -> dict[str, Any]:
    st = row.state_json or {}
    comp = (st.get("findings") or {}).get("compliance_reporting") or {}
    risk = st.get("risk") or {}
    budget = st.get("budget") or {}
    return {
        "case_id": row.case_id,
        "status": row.status,
        "awaiting": row.status in AWAITING,
        "alert_ids": row.alert_ids,
        "subject_customer_ids": row.subject_customer_ids,
        "assigned_to": row.assigned_to,
        "assigned_name": users.get(row.assigned_to or "", ""),
        "region": row.region,
        "business_unit": row.business_unit,
        "classification": row.classification,
        "risk_score": risk.get("score"),
        "risk_tier": risk.get("tier"),
        "recommendation": comp.get("recommendation"),
        "primary_typology": comp.get("primary_typology"),
        "confidence": comp.get("confidence"),
        "tokens": (budget.get("input_tokens") or 0) + (budget.get("output_tokens") or 0),
        "elapsed_s": budget.get("elapsed_s"),
        "updated_at": row.updated_at,
    }


def _visible_cases(db: Session, p: Principal) -> list[Case]:
    q = select(Case)
    if p.region != "all":
        q = q.where(Case.region == p.region)
    if p.business_unit != "all":
        q = q.where(Case.business_unit == p.business_unit)
    if not p.pep_clearance:
        q = q.where(Case.classification != "restricted")
    rows = db.scalars(q.order_by(Case.updated_at.desc(), Case.case_id)).all()
    return [r for r in rows if policy.can_see_case(p, r)]  # same rule as GET /cases/{id}


@router.get("/cases", tags=["cases"])
def list_cases(
    p: User,
    db: DB,
    case_status: Annotated[str | None, Query(alias="status")] = None,
    limit: Annotated[int, Query(ge=1, le=500)] = 200,
) -> list[dict[str, Any]]:
    """Case queue: the cases this user may see (region, business unit, restricted/PEP)."""
    _require(db, p, "cases:read", "list_cases")
    rows = _visible_cases(db, p)
    if case_status == "awaiting":
        rows = [r for r in rows if r.status in AWAITING]
    elif case_status:
        rows = [r for r in rows if r.status == case_status]
    users = {u.user_id: u.display_name for u in db.scalars(select(UserRow))}
    out = [_summary(r, users) for r in rows[:limit]]
    _audit(db, p, "list_cases", "success", {"status": case_status, "limit": limit})
    return out


def _case_or_403(db: Session, p: Principal, case_id: str, action: str) -> Case:
    row = db.get(Case, case_id)
    if row is None or not policy.can_see_case(p, row):
        _audit(db, p, action, "denied", {"case_id": case_id}, case_id=case_id)
        raise Denied("case not found or not permitted")
    return row


# ----------------------------------------------------------------------------- network graph (8.3)
@router.get("/cases/{case_id}/graph", tags=["cases"])
def case_graph(
    case_id: str,
    p: User,
    db: DB,
    max_edges: Annotated[int, Query(ge=10, le=300)] = 80,
) -> dict[str, Any]:
    """Money-flow and relationship graph around the case subjects (2 hops), for drawing.

    Customers the user may not see are shown as 'restricted' with no details. Nodes and edges
    cited as evidence by the agents are flagged."""
    from fincrime.services import graph

    _require(db, p, "transactions:read", "case_graph", {"case_id": case_id})
    row = _case_or_403(db, p, case_id, "case_graph")
    g = None
    for cid in row.subject_customer_ids:
        sub = graph.build(db, cid, 2)
        g = sub if g is None else _compose(g, sub)
    if g is None:
        return {"nodes": [], "edges": [], "truncated": False}

    st = row.state_json or {}
    cited: set[str] = set()
    for f in (st.get("findings") or {}).values():
        cited |= {e.get("ref", "") for e in f.get("evidence", [])}
    cited |= {e.get("ref", "") for e in st.get("evidence", [])}

    visible = {
        n
        for n, d in g.nodes(data=True)
        if d.get("kind") == "customer"
        and (c := db.get(Customer, n)) is not None
        and policy.can_see_customer(p, c)
    }

    hidden: dict[str, str] = {}  # customer id -> neutral alias, so restricted ids are not revealed

    def node_id(n: str) -> str:
        if g.nodes[n].get("kind") != "customer" or n in visible:
            return n
        return hidden.setdefault(n, f"restricted-{len(hidden) + 1}")

    edges = []
    for u, v, k, d in g.edges(keys=True, data=True):
        edges.append(
            {
                "source": node_id(u),
                "target": node_id(v),
                "kind": d.get("kind", k),
                "amount_usd": d.get("amount_usd"),
                "count": d.get("count"),
                "sample_txn": d.get("sample_txn") if k == "money" else None,
                "cited": k == "money" and d.get("sample_txn") in cited,
            }
        )
    money = sorted((e for e in edges if e["kind"] == "money"), key=lambda e: -(e["amount_usd"] or 0))
    other = [e for e in edges if e["kind"] != "money"]
    keep = other + money[: max(0, max_edges - len(other))]
    used = {e["source"] for e in keep} | {e["target"] for e in keep}
    nodes = []
    for n, d in g.nodes(data=True):
        nid = node_id(n)
        if nid not in used and n not in row.subject_customer_ids:
            continue
        restricted = nid != n
        nodes.append(
            {
                "id": nid,
                "kind": d.get("kind"),
                "subject": n in row.subject_customer_ids,
                "cited": n in cited,
                "restricted": restricted,
                "is_pep": bool(d.get("is_pep")) and not restricted,
                "label": d.get("name") if d.get("kind") == "counterparty" else nid,
                "country": d.get("country"),
            }
        )
    nodes = list({n["id"]: n for n in nodes}.values())
    _audit(db, p, "case_graph", "success", {"case_id": case_id}, case_id=case_id)
    return {"nodes": nodes, "edges": keep, "truncated": len(money) + len(other) > len(keep)}


def _compose(a: Any, b: Any) -> Any:
    import networkx as nx

    return nx.compose(a, b)


# ----------------------------------------------------------------------------- audit trail (8.5)
def _audit_row(r: AuditLog) -> dict[str, Any]:
    return {
        "audit_id": r.audit_id,
        "ts": r.ts,
        "actor_type": r.actor_type,
        "actor_id": r.actor_id,
        "on_behalf_of": r.on_behalf_of,
        "action": r.action,
        "tool": r.tool,
        "outcome": r.outcome,
        "case_id": r.case_id,
        "resource_ids": r.resource_ids,
        "model": r.model,
        "prompt_version": r.prompt_version,
        "params_hash": r.params_hash,
        "hash": r.hash,
    }


@router.get("/cases/{case_id}/audit", tags=["audit"])
def case_audit(
    case_id: str,
    p: User,
    db: DB,
    limit: Annotated[int, Query(ge=1, le=2000)] = 500,
) -> list[dict[str, Any]]:
    """Audit trail of one case: user actions, agent tool calls and decisions (parameters are hashed)."""
    _require(db, p, "cases:read", "case_audit", {"case_id": case_id})
    _case_or_403(db, p, case_id, "case_audit")
    rows = db.scalars(
        select(AuditLog).where(AuditLog.case_id == case_id).order_by(AuditLog.audit_id.desc()).limit(limit)
    ).all()
    _audit(db, p, "case_audit", "success", {"case_id": case_id}, case_id=case_id)
    return [_audit_row(r) for r in rows]


@router.get("/audit", tags=["audit"])
def audit_log(
    p: User,
    db: DB,
    actor_id: str | None = None,
    action: str | None = None,
    outcome: str | None = None,
    limit: Annotated[int, Query(ge=1, le=2000)] = 200,
) -> list[dict[str, Any]]:
    """Whole audit log, newest first (auditor, MLRO, admin)."""
    params = {"actor_id": actor_id, "action": action, "outcome": outcome, "limit": limit}
    _require(db, p, "audit:read", "read_audit", params)
    q = select(AuditLog)
    if actor_id:
        q = q.where(AuditLog.actor_id == actor_id)
    if action:
        q = q.where(AuditLog.action == action)
    if outcome:
        q = q.where(AuditLog.outcome == outcome)
    rows = db.scalars(q.order_by(AuditLog.audit_id.desc()).limit(limit)).all()
    _audit(db, p, "read_audit", "success", params)
    return [_audit_row(r) for r in rows]


@router.get("/audit/verify", tags=["audit"])
def audit_verify(p: User, db: DB) -> dict[str, Any]:
    """Check the audit log's hash chain (tamper evidence)."""
    _require(db, p, "audit:read", "verify_audit")
    ok, bad = verify_chain(db)
    n = db.query(AuditLog).count()
    _audit(db, p, "verify_audit", "success", {"ok": ok})
    return {"ok": ok, "first_bad_audit_id": bad, "rows": n}


# ----------------------------------------------------------------------------- feedback (8.4)
class FeedbackIn(BaseModel):
    rating: int = Field(ge=1, le=5)
    comment: str = Field(default="", max_length=1000)


def _ensure_feedback_table(db: Session) -> None:
    Base.metadata.create_all(
        db.get_bind(), tables=[cast(Table, Feedback.__table__)]
    )  # databases from before Day 8


@router.post("/cases/{case_id}/feedback", status_code=201, tags=["cases"])
def case_feedback(case_id: str, body: FeedbackIn, p: User, db: DB) -> dict[str, Any]:
    """Satisfaction rating (1-5) of the AI output on a case. One rating per user per case; a new one
    replaces the old."""
    params = {"case_id": case_id, "rating": body.rating}
    _require(db, p, "cases:investigate", "case_feedback", params)
    _case_or_403(db, p, case_id, "case_feedback")
    _ensure_feedback_table(db)
    now = datetime.now(UTC).replace(tzinfo=None, microsecond=0)
    row = db.scalar(select(Feedback).where(Feedback.case_id == case_id, Feedback.user_id == p.user_id))
    if row is None:
        row = Feedback(case_id=case_id, user_id=p.user_id, rating=body.rating, comment="", created_at=now)
        db.add(row)
    row.rating, row.comment, row.created_at = body.rating, body.comment, now
    _audit(db, p, "case_feedback", "success", params, case_id=case_id)  # commits the row too
    return {"case_id": case_id, "user_id": p.user_id, "rating": body.rating}


@router.get("/cases/{case_id}/feedback", tags=["cases"])
def get_case_feedback(case_id: str, p: User, db: DB) -> dict[str, Any]:
    _require(db, p, "cases:read", "get_case_feedback", {"case_id": case_id})
    _case_or_403(db, p, case_id, "get_case_feedback")
    _ensure_feedback_table(db)
    rows = db.scalars(select(Feedback).where(Feedback.case_id == case_id)).all()
    mine = next((r for r in rows if r.user_id == p.user_id), None)
    return {
        "count": len(rows),
        "average": round(sum(r.rating for r in rows) / len(rows), 2) if rows else None,
        "mine": {"rating": mine.rating, "comment": mine.comment} if mine else None,
    }


# ----------------------------------------------------------------------------- metrics (8.9)
def _pct(values: list[float], q: float) -> float | None:
    if not values:
        return None
    v = sorted(values)
    return round(v[min(len(v) - 1, int(round(q * (len(v) - 1))))], 1)


def _latest_eval() -> dict[str, Any] | None:
    out = get_settings().active_data_dir() / "eval"
    for mode in ("live", "mock"):
        f = out / f"eval_{mode}_latest.json"
        if f.exists():
            rep = json.loads(f.read_text(encoding="utf-8"))
            return {
                "mode": mode,
                "passed": rep.get("passed"),
                "started_at": (rep.get("run") or {}).get("started_at"),
                "commit": (rep.get("run") or {}).get("commit"),
                "gate_failures": rep.get("gate_failures", []),
                "thresholds": [t for t in rep.get("thresholds", []) if t.get("status") != "skipped"],
            }
    return None


@router.get("/metrics/summary", tags=["metrics"])
def metrics_summary(p: User, db: DB) -> dict[str, Any]:
    """Operations, AI quality, cost and business numbers over the cases this user may see."""
    _require(db, p, "cases:read", "metrics_summary")
    s = get_settings()
    price_in, price_out = s.llm_prices.get(s.llm_model, [0.0, 0.0])
    rows = _visible_cases(db, p)
    status = Counter(r.status for r in rows)
    run, elapsed, tokens, costs = [], [], [], []
    recs: Counter[str] = Counter()
    decided = overridden = 0
    per_case = []
    for r in rows:
        st = r.state_json or {}
        b = st.get("budget") or {}
        if not b.get("steps"):
            continue
        run.append(r.case_id)
        tin, tout = b.get("input_tokens") or 0, b.get("output_tokens") or 0
        cost = tin / 1e6 * price_in + tout / 1e6 * price_out
        tokens.append(tin + tout)
        costs.append(cost)
        if b.get("elapsed_s"):
            elapsed.append(float(b["elapsed_s"]))
        comp = (st.get("findings") or {}).get("compliance_reporting") or {}
        if comp.get("recommendation"):
            recs[comp["recommendation"]] += 1
        d = st.get("human_decision")
        if d:
            decided += 1
            overridden += d.get("decision") == "reject"
        per_case.append(
            {
                "case_id": r.case_id,
                "status": r.status,
                "tokens": tin + tout,
                "cost_usd": round(cost, 4),
                "elapsed_s": b.get("elapsed_s"),
                "tool_calls": b.get("tool_calls"),
                "recommendation": comp.get("recommendation"),
                "updated_at": r.updated_at,
            }
        )
    _ensure_feedback_table(db)
    visible_ids = {r.case_id for r in rows}
    ratings = [f.rating for f in db.scalars(select(Feedback)) if f.case_id in visible_ids]
    _audit(db, p, "metrics_summary", "success")
    return {
        "cases": {"total": len(rows), "by_status": dict(status), "run": len(run)},
        "latency_s": {
            "p50": _pct(elapsed, 0.5),
            "p95": _pct(elapsed, 0.95),
            "median": round(median(elapsed), 1) if elapsed else None,
        },
        "cost": {
            "model": s.llm_model,
            "price_per_mtok": [price_in, price_out],
            "total_usd": round(sum(costs), 4),
            "per_case_usd": round(sum(costs) / len(costs), 4) if costs else None,
            "tokens_total": sum(tokens),
            "tokens_per_case": round(sum(tokens) / len(tokens)) if tokens else None,
        },
        "recommendations": dict(recs),
        "decisions": {
            "decided": decided,
            "rejected": overridden,
            "override_rate": round(overridden / decided, 3) if decided else None,
        },
        "satisfaction": {
            "ratings": len(ratings),
            "average": round(sum(ratings) / len(ratings), 2) if ratings else None,
            "distribution": dict(Counter(ratings)),
        },
        "per_case": per_case,
        "latest_eval": _latest_eval(),
    }
