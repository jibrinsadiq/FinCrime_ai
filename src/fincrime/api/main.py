"""FinCrime AI API.

Every endpoint except /health and the local JWKS needs a valid bearer token. Each request is
checked with RBAC (what the user may do) and ABAC (which records they may see), and every data
access, allowed or denied, is written to the hash-chained audit log.

Run:  uv run fincrime serve
"""

from __future__ import annotations

import hashlib
import json
from collections.abc import Callable, Iterator
from datetime import UTC, datetime
from typing import Annotated

from fastapi import Depends, FastAPI, Header, HTTPException, Query, Request, status
from fastapi.responses import JSONResponse, Response, StreamingResponse
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from fincrime.audit.log import record
from fincrime.auth import policy
from fincrime.auth.tokens import Principal, TokenError, jwks, validate_token
from fincrime.config import get_settings
from fincrime.db.models import Account, Alert, Case, Customer, IdempotencyKey, Transaction
from fincrime.db.session import session_scope
from fincrime.guardrails.pii import install_log_redaction
from fincrime.llm.client import LLMConfigError
from fincrime.orchestrator import (
    OrchestratorContext,
    RunResult,
    authorize,
    get_run,
    live_context,
    stream_case,
)
from fincrime.orchestrator import run_case as orchestrate

from .schemas import (
    AlertOut,
    CaseCreate,
    CaseOut,
    CustomerOut,
    DecisionIn,
    MeOut,
    RunOut,
    TransactionOut,
)

app = FastAPI(
    title="FinCrime AI",
    version="0.8.0",
    description="Multi-agent financial crime investigation platform (synthetic data).",
)
bearer = HTTPBearer(auto_error=False)
install_log_redaction()  # Day 7: PII redaction on the fincrime loggers


def get_db() -> Iterator[Session]:
    yield from session_scope(get_settings().db_url())


DB = Annotated[Session, Depends(get_db)]


def get_principal(creds: Annotated[HTTPAuthorizationCredentials | None, Depends(bearer)]) -> Principal:
    if creds is None:
        raise HTTPException(
            status.HTTP_401_UNAUTHORIZED, "missing bearer token", headers={"WWW-Authenticate": "Bearer"}
        )
    try:
        p = validate_token(creds.credentials)
        if get_settings().auth_mode == "entra":
            p = _with_directory_attributes(p)
        return p
    except TokenError as e:
        raise HTTPException(
            status.HTTP_401_UNAUTHORIZED,
            f"invalid token: {e}",
            headers={"WWW-Authenticate": 'Bearer error="invalid_token"'},
        ) from e


def _with_directory_attributes(p: Principal) -> Principal:
    """Entra mode (S.1): roles come from the token's app roles; region, business unit, PII access and PEP
    clearance come from our users table (the entitlement store), matched on the Entra object id, then on
    the e-mail. A user who is not in the table keeps the deny-all defaults. Unknown role names are dropped."""
    import dataclasses

    from fincrime.db.models import User as UserRow

    for db in session_scope(get_settings().db_url()):
        row = db.get(UserRow, p.user_id)
        if row is None and p.email:
            row = db.scalars(select(UserRow).where(func.lower(UserRow.email) == p.email.lower())).first()
        roles = tuple(r for r in p.roles if r in policy.ROLE_PERMISSIONS)
        if row is None:
            return dataclasses.replace(p, roles=roles)
        return dataclasses.replace(
            p,
            roles=roles,
            region=row.region,
            business_unit=row.business_unit,
            pii_access=row.pii_access,
            pep_clearance=row.pep_clearance,
        )
    return p


User = Annotated[Principal, Depends(get_principal)]


class Denied(Exception):
    def __init__(self, detail: str) -> None:
        self.detail = detail


@app.exception_handler(Denied)
async def _denied(_: Request, exc: Denied) -> JSONResponse:
    return JSONResponse(status_code=403, content={"detail": exc.detail})


def _audit(
    db: Session,
    p: Principal,
    action: str,
    outcome: str,
    params: object = None,
    resources: list[str] | None = None,
    case_id: str | None = None,
) -> None:
    record(
        db,
        actor_type="user",
        actor_id=p.user_id,
        action=action,
        outcome=outcome,
        params=params,
        resource_ids=resources,
        case_id=case_id,
    )


def _require(db: Session, p: Principal, perm: str, action: str, params: object = None) -> None:
    try:
        policy.require(p, perm)
    except policy.PermissionDenied as e:
        _audit(db, p, action, "denied", params)
        raise Denied(str(e)) from e


def _customer_or_403(db: Session, p: Principal, customer_id: str, action: str) -> Customer:
    c = db.get(Customer, customer_id)
    if c is None or not policy.can_see_customer(p, c):
        _audit(db, p, action, "denied", {"customer_id": customer_id}, [customer_id])
        # Same answer for "missing" and "not allowed", so users cannot probe for records.
        raise Denied("customer not found or not permitted")
    return c


@app.get("/health")
def health() -> dict[str, str]:
    return {"status": "ok"}


@app.get("/.well-known/jwks.json")
def local_jwks() -> dict:
    """Local stand-in for Entra ID's published signing keys."""
    return jwks()


@app.get("/me", response_model=MeOut)
def me(p: User) -> MeOut:
    return MeOut(
        user_id=p.user_id,
        name=p.name,
        roles=list(p.roles),
        region=p.region,
        business_unit=p.business_unit,
        pii_access=p.pii_access,
        pep_clearance=p.pep_clearance,
        permissions=sorted(policy.permissions(p)),
    )


@app.get("/customers/{customer_id}", response_model=CustomerOut)
def get_customer(customer_id: str, p: User, db: DB) -> CustomerOut:
    _require(db, p, "customers:read", "get_customer", {"customer_id": customer_id})
    c = _customer_or_403(db, p, customer_id, "get_customer")
    accounts = db.scalars(select(Account.account_id).where(Account.customer_id == customer_id)).all()
    _audit(db, p, "get_customer", "success", {"customer_id": customer_id}, [customer_id])
    return CustomerOut(**policy.customer_view(p, c), account_ids=list(accounts))


@app.get("/accounts/{account_id}/transactions", response_model=list[TransactionOut])
def get_transactions(
    account_id: str,
    p: User,
    db: DB,
    date_from: datetime | None = None,
    date_to: datetime | None = None,
    limit: Annotated[int, Query(ge=1, le=1000)] = 200,
) -> list[Transaction]:
    params = {"account_id": account_id, "from": date_from, "to": date_to, "limit": limit}
    _require(db, p, "transactions:read", "get_transactions", params)
    acct = db.get(Account, account_id)
    if acct is None:
        _audit(db, p, "get_transactions", "denied", params, [account_id])
        raise Denied("account not found or not permitted")
    _customer_or_403(db, p, acct.customer_id, "get_transactions")
    q = select(Transaction).where(Transaction.account_id == account_id)
    if date_from:
        q = q.where(Transaction.timestamp >= date_from)
    if date_to:
        q = q.where(Transaction.timestamp <= date_to)
    rows = db.scalars(q.order_by(Transaction.timestamp).limit(limit)).all()
    _audit(db, p, "get_transactions", "success", params, [account_id])
    return list(rows)


@app.get("/alerts", response_model=list[AlertOut])
def list_alerts(
    p: User,
    db: DB,
    alert_status: Annotated[str | None, Query(alias="status")] = None,
    limit: Annotated[int, Query(ge=1, le=500)] = 100,
) -> list[Alert]:
    _require(db, p, "alerts:read", "list_alerts")
    q = (
        select(Alert)
        .join(Customer, Customer.customer_id == Alert.customer_id)
        .where(*policy.customer_filter(p, Customer))
    )
    if alert_status:
        q = q.where(Alert.status == alert_status)
    rows = db.scalars(q.order_by(Alert.triggered_at.desc()).limit(limit)).all()
    _audit(db, p, "list_alerts", "success", {"status": alert_status, "limit": limit})
    return list(rows)


@app.get("/knowledge/search")
def knowledge_search(
    p: User,
    db: DB,
    q: Annotated[str, Query(min_length=2, max_length=300)],
    types: Annotated[str | None, Query(description="comma-separated doc types")] = None,
    k: Annotated[int, Query(ge=1, le=20)] = 5,
) -> list[dict]:
    """Day 5 hybrid search. No extra permission: each passage's own ACL decides what is returned."""
    from fincrime.knowledge.search import search

    doc_types = [t for t in (types or "").split(",") if t]
    res = search(db, p, get_settings().active_data_dir(), q, doc_types, k=k)
    _audit(
        db,
        p,
        "knowledge_search",
        "success",
        {"q": q, "types": doc_types, "k": k},
        [r["citation"] for r in res],
    )
    return res


@app.get("/cases/{case_id}", response_model=CaseOut)
def get_case(case_id: str, p: User, db: DB) -> Case:
    _require(db, p, "cases:read", "get_case", {"case_id": case_id})
    case = db.get(Case, case_id)
    if case is None or not policy.can_see_case(p, case):
        _audit(db, p, "get_case", "denied", {"case_id": case_id}, case_id=case_id)
        raise Denied("case not found or not permitted")
    _audit(db, p, "get_case", "success", {"case_id": case_id}, case_id=case_id)
    return case


@app.post("/cases", response_model=CaseOut, status_code=201)
def create_case(
    body: CaseCreate,
    p: User,
    db: DB,
    idempotency_key: Annotated[str, Header(alias="Idempotency-Key", min_length=8, max_length=128)],
) -> CaseOut | JSONResponse:
    params = body.model_dump()
    _require(db, p, "cases:create", "create_case", params)
    req_hash = hashlib.sha256(json.dumps(params, sort_keys=True).encode()).hexdigest()
    prior = db.get(IdempotencyKey, idempotency_key)
    if prior is not None:
        if prior.user_id != p.user_id or prior.request_hash != req_hash:
            raise HTTPException(409, "Idempotency-Key already used for a different request")
        return JSONResponse(status_code=201, content=prior.response_json)

    alerts = db.scalars(select(Alert).where(Alert.alert_id.in_(body.alert_ids))).all()
    if len(alerts) != len(set(body.alert_ids)):
        _audit(db, p, "create_case", "denied", params)
        raise Denied("alert not found or not permitted")
    customers = [_customer_or_403(db, p, cid, "create_case") for cid in {a.customer_id for a in alerts}]
    if any(a.status != "open" for a in alerts):
        raise HTTPException(409, "one or more alerts are already in a case or closed")

    now = datetime.now(UTC).replace(tzinfo=None, microsecond=0)
    n = (db.scalar(select(func.count()).select_from(Case)) or 0) + 1
    case_id = f"CASE-{n:05d}"
    while db.get(Case, case_id) is not None:
        n += 1
        case_id = f"CASE-{n:05d}"
    lead = customers[0]
    case = Case(
        case_id=case_id,
        alert_ids=sorted(body.alert_ids),
        subject_customer_ids=sorted(c.customer_id for c in customers),
        assigned_to=p.user_id,
        status="new",
        region=lead.region,
        business_unit=lead.business_unit,
        classification="restricted" if any(c.is_pep for c in customers) else "confidential",
        state_json={},
        created_by=p.user_id,
        created_at=now,
        updated_at=now,
    )
    db.add(case)
    for a in alerts:
        a.status = "in_case"
    out = CaseOut.model_validate(case)
    db.add(
        IdempotencyKey(
            key=idempotency_key,
            user_id=p.user_id,
            request_hash=req_hash,
            response_json=json.loads(out.model_dump_json()),
            created_at=now,
        )
    )
    _audit(db, p, "create_case", "success", params, body.alert_ids, case_id)  # commits everything
    return out


# ----------------------------------------------------------------------------- Day 4: case runs
ContextFactory = Callable[[Principal], OrchestratorContext]


def get_orchestrator_context() -> ContextFactory:
    """Real models from .env. Tests override this dependency with scripted mock models."""
    return live_context


def _run_out(case_id: str, res: RunResult) -> RunOut:
    c = res.case
    comp = c.findings.get("compliance_reporting") if c else None
    return RunOut(
        case_id=case_id,
        status=res.status,
        awaiting_approval=res.awaiting_approval,
        pause=res.pause,
        approvals=[a.model_dump(mode="json") for a in c.approvals] if c else [],
        next=res.next,
        error=res.error,
        risk=c.risk.model_dump() if c and c.risk else None,
        routing=[d.model_dump(mode="json") for d in c.plan] if c else [],
        findings={
            k: {
                "complete": f.complete,
                "typologies": f.typologies,
                "confidence": f.confidence,
                "summary": f.summary,
                "error": f.error,
            }
            for k, f in (c.findings.items() if c else [])
        },
        recommendation=comp.recommendation if comp else None,
        narrative=comp.narrative if comp else None,
        validation=c.validation.model_dump() if c and c.validation else None,
        budget=c.budget.model_dump() if c else {},
        errors=[f"{e.where}: {e.message}" for e in c.errors] if c else [],
        events=res.events,
    )


def _authorize_run(db: Session, p: Principal, case_id: str, action: str) -> None:
    try:
        authorize(case_id, p, "start")
    except policy.PermissionDenied as e:
        _audit(db, p, action, "denied", {"case_id": case_id}, case_id=case_id)
        raise Denied(str(e)) from e


@app.post("/cases/{case_id}/run", response_model=RunOut)
def run_case(
    case_id: str,
    p: User,
    db: DB,
    factory: Annotated[ContextFactory, Depends(get_orchestrator_context)],
    fresh: bool = False,
    stream: bool = False,
) -> RunOut | StreamingResponse:
    """Run the agents on a case: Supervisor, specialists, Compliance & Reporting, validation, then
    pause for human approval. If an earlier run stopped part-way it is resumed; `fresh=true`
    starts over. `stream=true` returns server-sent events, one per completed step."""
    _authorize_run(db, p, case_id, "run_case")
    try:
        ctx = factory(p)
    except LLMConfigError as e:
        raise HTTPException(503, f"LLM not configured: {e}") from e
    _audit(db, p, "run_case", "success", {"case_id": case_id, "fresh": fresh}, case_id=case_id)
    if stream:

        def events() -> Iterator[str]:
            for ev in stream_case(case_id, ctx, fresh=fresh):
                yield f"event: {ev['node']}\ndata: {json.dumps(ev, default=str)}\n\n"

        return StreamingResponse(events(), media_type="text/event-stream")
    return _run_out(case_id, orchestrate(case_id, ctx, fresh=fresh))


@app.get("/cases/{case_id}/run", response_model=RunOut)
def get_case_run(case_id: str, p: User, db: DB) -> RunOut:
    """Latest run state of a case (from the checkpoint store)."""
    _require(db, p, "cases:read", "get_case_run", {"case_id": case_id})
    case = db.get(Case, case_id)
    if case is None or not policy.can_see_case(p, case):
        _audit(db, p, "get_case_run", "denied", {"case_id": case_id}, case_id=case_id)
        raise Denied("case not found or not permitted")
    res = get_run(case_id)
    if res is None:
        raise HTTPException(404, "this case has not been run yet")
    _audit(db, p, "get_case_run", "success", {"case_id": case_id}, case_id=case_id)
    return _run_out(case_id, res)


@app.post("/cases/{case_id}/decision", response_model=RunOut)
def decide_case(
    case_id: str,
    body: DecisionIn,
    p: User,
    db: DB,
    factory: Annotated[ContextFactory, Depends(get_orchestrator_context)],
    idempotency_key: Annotated[str, Header(alias="Idempotency-Key", min_length=8, max_length=128)],
) -> RunOut | JSONResponse:
    """Answer a case's approval pause (Day 7): `approve`, `reject` or `more_info`.

    Role checks per recommendation and the four-eyes rule on SAR drafts are in
    `orchestrator/approval.py`. Retrying with the same `Idempotency-Key` and body returns the first
    answer without deciding twice; the same key with a different body is refused (409)."""
    from fincrime.orchestrator.approval import DecisionError

    params = {"case_id": case_id, **body.model_dump()}
    _require(db, p, "cases:decide_routine", "case_decision", params)  # finer rules in approval.py
    row = db.get(Case, case_id)
    if row is None or not policy.can_see_case(p, row):
        _audit(db, p, "case_decision", "denied", params, case_id=case_id)
        raise Denied("case not found or not permitted")
    req_hash = hashlib.sha256(json.dumps(params, sort_keys=True).encode()).hexdigest()
    prior = db.get(IdempotencyKey, idempotency_key)
    if prior is not None:
        if prior.user_id != p.user_id or prior.request_hash != req_hash:
            raise HTTPException(409, "Idempotency-Key already used for a different request")
        return JSONResponse(status_code=200, content=prior.response_json, headers={"Idempotent-Replay": "1"})
    try:
        ctx = factory(p)
    except LLMConfigError as e:
        if body.decision == "more_info":  # only more_info runs the agents again
            raise HTTPException(503, f"LLM not configured: {e}") from e
        ctx = OrchestratorContext(principal=p, llm_for=lambda _agent: None)
    try:
        res = orchestrate(case_id, ctx, "decide", decision=body.model_dump())
    except policy.PermissionDenied as e:
        _audit(db, p, "case_decision", "denied", params, case_id=case_id)
        raise Denied(str(e)) from e
    except (DecisionError, ValueError) as e:
        _audit(db, p, "case_decision", "rejected", params, case_id=case_id)
        raise HTTPException(409, str(e)) from e
    out = _run_out(case_id, res)
    db.add(
        IdempotencyKey(
            key=idempotency_key,
            user_id=p.user_id,
            request_hash=req_hash,
            response_json=json.loads(out.model_dump_json()),
            created_at=datetime.now(UTC).replace(tzinfo=None, microsecond=0),
        )
    )
    _audit(db, p, "case_decision", "success", params, case_id=case_id)  # commits the key too
    return out


def _case_for_report(db: Session, p: Principal, case_id: str, action: str):
    from fincrime.reports.sar import load_case

    _require(db, p, "cases:read", action, {"case_id": case_id})
    row = db.get(Case, case_id)
    if row is None or not policy.can_see_case(p, row):
        _audit(db, p, action, "denied", {"case_id": case_id}, case_id=case_id)
        raise Denied("case not found or not permitted")
    return load_case(db, p, case_id)


@app.get("/cases/{case_id}/risk")
def get_case_risk(case_id: str, p: User, db: DB) -> dict:
    """Risk score of a case with its SHAP explanation (Day 6). Uses the saved case state, or scores the
    case now if the agents have not run yet."""
    case = _case_for_report(db, p, case_id, "get_case_risk")
    _audit(db, p, "get_case_risk", "success", {"case_id": case_id}, case_id=case_id)
    return case.risk.model_dump() if case.risk else {}


@app.get("/cases/{case_id}/report", response_model=None)
def get_case_report(
    case_id: str,
    p: User,
    db: DB,
    format: Annotated[str, Query(pattern="^(json|md|pdf|nca-json|nca-md)$")] = "json",  # noqa: A002
    daml: bool = False,
    prohibited_act: Annotated[str, Query(max_length=500)] = "",
) -> Response | dict:
    """SAR-style case report (Day 6): 5W+H narrative, risk score with SHAP factors, evidence table and
    citations. Customer names are masked for users without PII access. Internal use only (tipping-off).
    `nca-json` / `nca-md` map it onto the UK NCA SAR Portal fields with glossary codes (stretch S.5);
    `daml=true` adds a defence request (XXS99XX) for `prohibited_act`."""
    from fincrime.reports import nca
    from fincrime.reports.render import to_markdown, to_pdf
    from fincrime.reports.sar import build_report

    case = _case_for_report(db, p, case_id, "export_report")
    try:
        rep = build_report(db, p, case)
    except policy.PermissionDenied as e:
        _audit(db, p, "export_report", "denied", {"case_id": case_id}, case_id=case_id)
        raise Denied(str(e)) from e
    _audit(
        db,
        p,
        "export_report",
        "success",
        {"case_id": case_id, "format": format, "report_id": rep.report_id, "daml": daml},
        case_id=case_id,
    )
    headers = {"Cache-Control": "no-store", "X-Report-Id": rep.report_id}
    if format.startswith("nca-"):
        sar = nca.build_nca_sar(db, p, rep, daml=daml, prohibited_act=prohibited_act)
        if format == "nca-md":
            return Response(nca.to_markdown(sar), media_type="text/markdown; charset=utf-8", headers=headers)
        return sar.model_dump(mode="json")
    if format == "md":
        return Response(to_markdown(rep), media_type="text/markdown; charset=utf-8", headers=headers)
    if format == "pdf":
        headers["Content-Disposition"] = f'attachment; filename="{case_id}_report.pdf"'
        return Response(to_pdf(rep), media_type="application/pdf", headers=headers)
    return rep.model_dump(mode="json")


# Day 8 (D23): endpoints for the analyst UI. Imported last: the module uses the helpers above.
from .workbench import router as _workbench  # noqa: E402

app.include_router(_workbench)
