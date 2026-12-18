"""Deterministic pre-processing: everything computable is computed before any agent runs
(docs/02_solution_paradigm.md). Produces a new InvestigationCase for a case id."""

from __future__ import annotations

from datetime import date

from sqlalchemy import select
from sqlalchemy.orm import Session

from fincrime.auth.tokens import Principal
from fincrime.case.state import DeterministicFindings, InvestigationCase, UserContext
from fincrime.db.models import Account, Counterparty, Customer, KYCProfile, Transaction
from fincrime.services import access, graph, risk, rules, screening

REVIEW_REFERENCE_DATE = date(2026, 12, 1)  # end of the synthetic data period


def kyc_gaps(db: Session, customer_ids: list[str]) -> list[str]:
    gaps = []
    for cid in customer_ids:
        k = db.scalars(select(KYCProfile).where(KYCProfile.customer_id == cid)).first()
        c = db.get(Customer, cid)
        if k is None:
            gaps.append(f"{cid}: no KYC profile")
            continue
        if not k.id_verified:
            gaps.append(f"{cid}: identity not verified")
        if k.next_review_due < REVIEW_REFERENCE_DATE:
            gaps.append(f"{cid}: KYC review overdue since {k.next_review_due}")
        if c is not None and c.customer_type == "business" and not k.ubo_ids:
            gaps.append(f"{cid}: no beneficial owner recorded")
        if (
            c is not None
            and c.customer_type == "business"
            and c.incorporation_date
            and (REVIEW_REFERENCE_DATE - c.incorporation_date).days < 365
        ):
            gaps.append(f"{cid}: company incorporated less than a year ago")
    return gaps


def preprocess(db: Session, p: Principal, case_id: str) -> InvestigationCase:
    row = access.case(db, p, case_id)  # raises PermissionDenied for out-of-scope users
    subjects = [cid for cid in row.subject_customer_ids if access.visible(db, p, cid)]
    accounts = list(db.scalars(select(Account.account_id).where(Account.customer_id.in_(subjects))))

    hits = [h for a in accounts for h in rules.run_rules(db, a)]
    for h in hits:  # counterparties behind each hit, so agents can cite them (Day 7 eval: CPT coverage)
        h.counterparty_ids = sorted(
            set(
                db.scalars(
                    select(Transaction.counterparty_id)
                    .join(Counterparty, Counterparty.counterparty_id == Transaction.counterparty_id)
                    .where(Transaction.txn_id.in_(h.txn_ids), Counterparty.is_internal.is_(False))
                )
            )
        )
    cpt_ids = set(db.scalars(select(Transaction.counterparty_id).where(Transaction.account_id.in_(accounts))))
    names = [(c, access.customer(db, p, c).full_name) for c in subjects]
    names += [
        (c.counterparty_id, c.name)
        for c in db.scalars(
            select(Counterparty).where(
                Counterparty.counterparty_id.in_(cpt_ids), Counterparty.is_internal.is_(False)
            )
        )
    ]
    det = DeterministicFindings(
        rule_hits=hits,
        screening_hits=screening.screen(db, names),
        graph=[graph.metrics(db, c, 2) for c in subjects[:4]],
        kyc_gaps=kyc_gaps(db, subjects),
    )
    case = InvestigationCase(
        case_id=case_id,
        alert_ids=list(row.alert_ids),
        subject_customer_ids=subjects,
        account_ids=accounts,
        status="in_analysis",
        requested_by=UserContext(
            user_id=p.user_id,
            roles=list(p.roles),
            region=p.region,
            business_unit=p.business_unit,
            pii_access=p.pii_access,
            pep_clearance=p.pep_clearance,
        ),
        deterministic=det,
    )
    case.risk = risk.score(det, db, accounts, list(row.alert_ids))
    return case
