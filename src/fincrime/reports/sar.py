"""SAR-style case report (checklist 6.7): structured data built from the InvestigationCase.

The report is a DRAFT for internal review. It holds the 5W+H narrative from Compliance & Reporting,
the risk score with SHAP factors, an evidence table where every row is resolved against the data the
reader may see, and the list of cited policy / regulation passages. Rendering to Markdown and PDF is in
`fincrime.reports.render`.

Access rules: the reader needs `cases:read` and must be able to see the case; customer names are
masked for readers without PII access (also inside the narrative text); evidence the reader may not
see is shown as restricted instead of being resolved.
"""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.orm import Session

from fincrime.agents.schemas import REF_RE
from fincrime.auth import policy
from fincrime.auth.tokens import Principal
from fincrime.case.state import EvidenceItem, InvestigationCase, RiskScore
from fincrime.db.models import (
    Account,
    Alert,
    Counterparty,
    Customer,
    Document,
    Transaction,
    WatchlistEntry,
)
from fincrime.knowledge.search import allowed
from fincrime.services import access

REPORT_FORMAT_VERSION = "sar-report-1.0"
BANNER = (
    "CONFIDENTIAL - INTERNAL USE ONLY. Draft suspicious activity report prepared with AI assistance. "
    "Do not disclose its existence or content to the subject or any third party (tipping-off offence)."
)
SECTIONS = ["who", "what", "when", "where", "why", "how"]
RECOMMENDATION_TEXT = {
    "draft_sar": "File a SAR (draft prepared)",
    "escalate_l2": "Escalate to level 2 investigation",
    "close_false_positive": "Close as false positive",
}


class Subject(BaseModel):
    customer_id: str
    name: str
    customer_type: str
    segment: str
    occupation: str
    risk_rating: str
    is_pep: bool
    accounts: list[str] = []


class EvidenceRow(BaseModel):
    ref: str
    kind: str
    details: str
    note: str = ""
    source: str = ""


class Citation(BaseModel):
    ref: str
    title: str
    section: str = ""
    doc_type: str = ""
    version: str = ""
    effective_date: str = ""


class SarReport(BaseModel):
    report_id: str
    format_version: str = REPORT_FORMAT_VERSION
    case_id: str
    generated_at: datetime
    generated_for: str
    banner: str = BANNER
    status: str
    is_draft: bool = True
    recommendation: str | None = None
    recommendation_text: str = "Not yet recommended (agents have not run)"
    subjects: list[Subject]
    alerts: list[dict[str, Any]]
    risk: RiskScore | None
    typologies: list[str]
    summary: str = ""
    narrative: dict[str, str]
    deterministic: dict[str, list[str]]
    evidence: list[EvidenceRow]
    citations: list[Citation]
    validation: dict[str, Any] | None = None
    human_decision: dict[str, Any] | None = None
    provenance: dict[str, Any]


def _masker(db: Session, p: Principal, case: InvestigationCase) -> dict[str, str]:
    """Full name -> masked name for every customer named in the case, when the reader lacks PII access."""
    if p.pii_access:
        return {}
    ids = set(case.subject_customer_ids)
    for f in case.findings.values():
        ids |= {e.ref for e in f.evidence if e.ref.startswith("CUS-")}
    out = {}
    for c in db.scalars(select(Customer).where(Customer.customer_id.in_(ids))):
        out[c.full_name] = policy.mask_name(c.full_name)
    return out


def _mask(text: str, names: dict[str, str]) -> str:
    for full, masked in sorted(names.items(), key=lambda kv: -len(kv[0])):
        text = text.replace(full, masked)
    return text


def _describe(db: Session, p: Principal, ref: str) -> tuple[str, str]:
    """(kind, details) for an evidence reference, resolved under the reader's permissions."""
    prefix = ref.split("-")[0]
    try:
        if prefix == "TXN":
            t = db.get(Transaction, ref)
            if t is None:
                return "transaction", "not found"
            access.account(db, p, t.account_id)
            cpt = db.get(Counterparty, t.counterparty_id)
            arrow = "from" if t.direction == "in" else "to"
            return "transaction", (
                f"{t.timestamp:%Y-%m-%d %H:%M} {t.account_id} {t.direction} {t.amount:,.2f} {t.currency} "
                f"({t.amount_usd:,.0f} USD) {t.channel} {arrow} {t.counterparty_id}"
                f"{f' {cpt.name}' if cpt and not cpt.is_internal else ''} [{t.country}]"
            )
        if prefix == "CPT":
            c = db.get(Counterparty, ref)
            if c is None:
                return "counterparty", "not found"
            where = "internal account " + (c.linked_account_id or "") if c.is_internal else c.country
            return "counterparty", f"{c.name} ({where}, bank country {c.bank_country})"
        if prefix == "CUS":
            c = access.customer(db, p, ref)
            v = policy.customer_view(p, c)
            return "customer", (
                f"{v['full_name']}, {v['customer_type']}, {v['occupation']}, segment {v['segment']}, "
                f"onboarding risk {v['risk_rating']}{', PEP' if v['is_pep'] else ''}"
            )
        if prefix == "ACC":
            a = access.account(db, p, ref)
            return "account", (
                f"{a.account_type} account of {a.customer_id}, {a.currency}, opened {a.opened_date}, "
                f"expected {a.expected_monthly_volume:,.0f}/month, {a.status}"
            )
        if prefix == "WL":
            w = db.get(WatchlistEntry, ref)
            if w is None:
                return "watchlist", "not found"
            return "watchlist", f"{w.list_type.upper()} list: {w.name} ({w.country}, {w.program})"
        if prefix == "DOC":
            doc_id, _, section = ref.partition("#")
            d = db.get(Document, doc_id)
            if d is None or not allowed(d, p):
                return "document", "restricted"
            return "document", f"{d.title}{f' / {section}' if section else ''} ({d.doc_type}, v{d.version})"
    except policy.PermissionDenied:
        return prefix.lower(), "restricted: outside your access"
    return "other", ref


def _citations(db: Session, p: Principal, refs: list[str]) -> list[Citation]:
    out: list[Citation] = []
    for ref in dict.fromkeys(r for r in refs if r.startswith("DOC-")):
        doc_id, _, section = ref.partition("#")
        d = db.get(Document, doc_id)
        if d is None or not allowed(d, p):
            continue
        out.append(
            Citation(
                ref=ref,
                title=d.title,
                section=section.replace("-", " ").replace("_", " "),
                doc_type=d.doc_type,
                version=d.version,
                effective_date=str(d.effective_date),
            )
        )
    return out


def build_report(db: Session, p: Principal, case: InvestigationCase) -> SarReport:
    """Build the report for one case as the reader `p` (raises PermissionDenied if out of scope)."""
    policy.require(p, "cases:read")
    access.case(db, p, case.case_id)
    names = _masker(db, p, case)
    comp = case.findings.get("compliance_reporting")

    subjects = []
    for cid in case.subject_customer_ids:
        try:
            c = access.customer(db, p, cid)
        except policy.PermissionDenied:
            continue
        v = policy.customer_view(p, c)
        accts = [a for a in case.account_ids if (acc := db.get(Account, a)) and acc.customer_id == cid]
        subjects.append(
            Subject(
                customer_id=cid,
                name=v["full_name"],
                customer_type=v["customer_type"],
                segment=v["segment"],
                occupation=v["occupation"],
                risk_rating=v["risk_rating"],
                is_pep=v["is_pep"],
                accounts=accts,
            )
        )
    alerts = [
        {
            "alert_id": a.alert_id,
            "rule_id": a.rule_id,
            "triggered_at": f"{a.triggered_at:%Y-%m-%d %H:%M}",
            "severity": a.severity,
            "transactions": len(a.txn_ids),
        }
        for a in db.scalars(
            select(Alert).where(Alert.alert_id.in_(case.alert_ids)).order_by(Alert.triggered_at)
        )
    ]

    narrative = {s: _mask((comp.narrative or {}).get(s, ""), names) for s in SECTIONS} if comp else {}
    if not any(narrative.values()):
        narrative = {s: "Not drafted yet: run the agents on this case first." for s in SECTIONS}

    # evidence: Compliance & Reporting first (it cites what the report relies on), then the specialists
    items: list[EvidenceItem] = []
    order = ["compliance_reporting", "investigator", "kyc_screening"]
    for name in sorted(case.findings, key=lambda n: order.index(n) if n in order else 9):
        for e in case.findings[name].evidence:
            items.append(e.model_copy(update={"source_agent": e.source_agent or name}))
    items += case.evidence
    narrative_refs = REF_RE.findall(" ".join(narrative.values()))
    seen: set[str] = set()
    evidence: list[EvidenceRow] = []
    for ref, note, src in [(e.ref, e.note, e.source_agent or "") for e in items] + [
        (r, "cited in narrative", "compliance_reporting") for r in narrative_refs
    ]:
        if ref in seen:
            continue
        seen.add(ref)
        kind, details = _describe(db, p, ref)
        evidence.append(EvidenceRow(ref=ref, kind=kind, details=details, note=_mask(note, names), source=src))
    kind_order = ["customer", "account", "transaction", "counterparty", "watchlist", "graph", "document"]
    evidence.sort(key=lambda r: (kind_order.index(r.kind) if r.kind in kind_order else 9, r.ref))

    d = case.deterministic
    deterministic = {
        "rule_hits": sorted({f"{h.rule_id} on {h.account_id}: {h.description}" for h in d.rule_hits}),
        "screening_hits": [
            f"{h.screened_id} ~ {h.list_type} {h.entry_id} '{h.matched_name}' (score {h.score:.0f})"
            for h in d.screening_hits
        ],
        "network": [f"cycle: {' -> '.join(c)}" for g in d.graph for c in g.cycles[:3]]
        + [f"path to risk: {' -> '.join(r)}" for g in d.graph for r in g.risk_paths[:3]],
        "kyc_gaps": list(d.kyc_gaps),
    }
    comp_f = case.findings.get("compliance_reporting")
    if comp_f is not None and comp_f.complete:
        typologies = list(comp_f.typologies)  # the disposition's view: primary typology first (D20)
    else:
        typologies = sorted({t for f in case.findings.values() for t in f.typologies})
    provenance = {
        "agents": {
            k: {"model": f.model, "prompt_version": f.prompt_version, "confidence": f.confidence}
            for k, f in case.findings.items()
        },
        "risk_model": case.risk.model_version if case.risk else None,
        "report_format": REPORT_FORMAT_VERSION,
        "tokens": case.budget.input_tokens + case.budget.output_tokens,
    }
    now = datetime.now(UTC).replace(tzinfo=None, microsecond=0)
    return SarReport(
        report_id=f"RPT-{case.case_id}-{now:%Y%m%d%H%M%S}",
        case_id=case.case_id,
        generated_at=now,
        generated_for=p.user_id,
        status=case.status,
        is_draft=not (case.human_decision and case.human_decision.decision == "approve"),
        recommendation=comp.recommendation if comp else None,
        recommendation_text=(
            RECOMMENDATION_TEXT.get(comp.recommendation or "", "No recommendation")
            if comp
            else "Not yet recommended (agents have not run)"
        ),
        subjects=subjects,
        alerts=alerts,
        risk=case.risk,
        typologies=typologies,
        summary=_mask(comp.summary, names) if comp else "",
        narrative=narrative,
        deterministic=deterministic,
        evidence=evidence,
        citations=_citations(db, p, [e.ref for e in evidence]),
        validation=case.validation.model_dump() if case.validation else None,
        human_decision=case.human_decision.model_dump(mode="json") if case.human_decision else None,
        provenance=provenance,
    )


def load_case(db: Session, p: Principal, case_id: str) -> InvestigationCase:
    """The saved case state; if the agents have not run yet, the deterministic pre-processing only."""
    row = access.case(db, p, case_id)
    if row.state_json:
        return InvestigationCase.model_validate(row.state_json)
    from fincrime.services.preprocess import preprocess

    return preprocess(db, p, case_id)
