"""UK NCA SAR mapping of the case report (stretch S.5, decision D24).

Maps the jurisdiction-neutral `SarReport` (D4) onto the fields a reporter fills in on the UK Financial
Intelligence Unit's SAR Portal: reporter details, main subject, associated subjects, transactions and
the "reason for suspicion" text, which starts with the UKFIU glossary codes. A request for a Defence
Against Money Laundering (DAML) is only made when the MLRO asks for it (`daml=True`): it adds XXS99XX
and the prohibited act the firm wants a defence for.

This is a DRAFT for the MLRO. Nothing is sent to the NCA: the portal is filled in by a person. The
glossary codes come from the UKFIU "SAR Glossary Codes and Reporting Routes" booklet (June 2022 v2);
check them against the NCA's current booklet before filing.

Access: built from a `SarReport` that was already built for the reader, so masking and access rules
carry over (masked names stay masked, restricted evidence is left out). Transactions are re-read under
the reader's permissions.
"""

from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path

from pydantic import BaseModel
from sqlalchemy.orm import Session

from fincrime.auth import policy
from fincrime.auth.tokens import Principal
from fincrime.data.generator import FX_TO_USD
from fincrime.db.models import Account, Counterparty, Customer, Transaction
from fincrime.reports.sar import SECTIONS, SarReport, Subject
from fincrime.services import access

NCA_FORMAT_VERSION = "uk-nca-sar-1.0"
GLOSSARY_SOURCE = "UKFIU SAR Glossary Codes and Reporting Routes, June 2022 v2"
REPORTER = "FinCrime AI Demo Bank plc (synthetic)"
MAX_TRANSACTIONS = 50  # the portal takes many, but a reviewer reads the strongest ones first

# UKFIU glossary codes this system can suggest (code -> meaning, from the booklet named above).
GLOSSARY = {
    "XXS99XX": "Request for a defence under POCA (DAML)",
    "XXSNEXX": "Money laundering linked to sanctioned entities",
    "XXD7XX": "International politically exposed person",
    "XXD8XX": "Domestic politically exposed person",
    "XXPRFXX": "Professional enabler",
    "XXTBMLXX": "Trade-based money laundering",
    "XXPROPXX": "Purchase, sale or rental of real estate",
    "XXVAXX": "Virtual assets",
}
# Our typologies with a glossary code of their own. Structuring, pass-through, round-tripping, mule
# networks, shell layering, profile mismatch and high-risk geography have none: they are explained in
# the reason for suspicion text instead.
TYPOLOGY_CODES = {"sanctions_exposure": "XXSNEXX"}
DOMESTIC = "GB"
TRANSACTION_TYPES = {
    "cash": "Cash",
    "wire": "Electronic transfer (international)",
    "ach": "Electronic transfer (domestic)",
    "card": "Card payment",
    "cheque": "Cheque",
}


class NcaSubject(BaseModel):
    role: str  # main | associated
    subject_type: str  # person | legal_entity
    reference: str  # our customer / counterparty id
    surname: str = ""
    forenames: str = ""
    entity_name: str = ""
    date_of_birth: str = ""
    incorporation_date: str = ""
    nationality: str = ""  # country of incorporation for legal entities
    country_of_residence: str = ""
    occupation_or_business: str = ""
    accounts: list[str] = []
    pep: bool = False
    reason_for_association: str = ""


class NcaTransaction(BaseModel):
    reference: str
    date: str
    amount: float
    currency: str
    amount_gbp: float
    credit_debit: str  # credit = into the subject's account
    transaction_type: str
    subject_account: str
    other_party: str
    other_party_country: str


class NcaSar(BaseModel):
    format_version: str = NCA_FORMAT_VERSION
    glossary_source: str = GLOSSARY_SOURCE
    banner: str
    is_draft: bool = True
    generated_at: datetime
    generated_for: str
    reporter: dict[str, str]
    case_id: str
    source_report_id: str
    recommended_for_filing: bool
    daml_requested: bool
    prohibited_act: str = ""
    glossary_codes: list[str]
    glossary_meanings: dict[str, str]
    main_subject: NcaSubject | None
    associated_subjects: list[NcaSubject]
    transactions: list[NcaTransaction]
    total_gbp: float
    reason_for_suspicion: str
    notes: list[str]


def _split_name(name: str) -> tuple[str, str]:
    """(surname, forenames). Masked names ("J*** S****") split the same way."""
    parts = name.split()
    if len(parts) < 2:
        return name, ""
    return parts[-1], " ".join(parts[:-1])


def _subject(db: Session, p: Principal, s: Subject, role: str, reason: str = "") -> NcaSubject:
    c = db.get(Customer, s.customer_id)
    v = policy.customer_view(p, c) if c else {}
    person = s.customer_type == "individual"
    surname, forenames = _split_name(s.name) if person else ("", "")
    return NcaSubject(
        role=role,
        subject_type="person" if person else "legal_entity",
        reference=s.customer_id,
        surname=surname,
        forenames=forenames,
        entity_name="" if person else s.name,
        date_of_birth=str(v.get("date_of_birth") or "") if person else "",
        incorporation_date=str(v.get("incorporation_date") or "") if not person else "",
        nationality=str(v.get("nationality", "")),
        country_of_residence=str(v.get("residence_country", "")),
        occupation_or_business=s.occupation,
        accounts=list(s.accounts),
        pep=s.is_pep,
        reason_for_association=reason,
    )


def _transactions(db: Session, p: Principal, rep: SarReport) -> list[NcaTransaction]:
    out: list[NcaTransaction] = []
    for row in rep.evidence:
        if row.kind != "transaction" or row.details.startswith(("restricted", "not found")):
            continue
        t = db.get(Transaction, row.ref)
        if t is None:
            continue
        try:
            access.account(db, p, t.account_id)
        except policy.PermissionDenied:
            continue
        cpt = db.get(Counterparty, t.counterparty_id)
        if cpt is None:
            other = t.counterparty_id
        elif cpt.is_internal:
            other = f"internal account {cpt.linked_account_id}"
        else:
            other = f"{cpt.name} ({t.counterparty_id})"
        out.append(
            NcaTransaction(
                reference=t.txn_id,
                date=f"{t.timestamp:%Y-%m-%d}",
                amount=round(t.amount, 2),
                currency=t.currency,
                amount_gbp=round(t.amount_usd / FX_TO_USD["GBP"], 2),
                credit_debit="credit" if t.direction == "in" else "debit",
                transaction_type=TRANSACTION_TYPES.get(t.channel, t.channel),
                subject_account=t.account_id,
                other_party=other,
                other_party_country=cpt.bank_country if cpt else t.country,
            )
        )
    out.sort(key=lambda x: (x.date, x.reference))
    return out[:MAX_TRANSACTIONS]


def glossary_codes(rep: SarReport, subjects: list[NcaSubject], daml: bool) -> list[str]:
    """Suggested codes, DAML first (the UKFIU triages on it), then the order of GLOSSARY."""
    codes: set[str] = {TYPOLOGY_CODES[t] for t in rep.typologies if t in TYPOLOGY_CODES}
    if rep.deterministic.get("screening_hits") and any(
        "sanctions" in h for h in rep.deterministic["screening_hits"]
    ):
        codes.add("XXSNEXX")
    if "pep_unusual_activity" in rep.typologies or any(s.pep for s in subjects):
        for s in subjects:
            if s.pep or "pep_unusual_activity" in rep.typologies:
                codes.add("XXD8XX" if s.nationality == DOMESTIC else "XXD7XX")
    if daml:
        codes.add("XXS99XX")
    return [c for c in GLOSSARY if c in codes]


def _reason_text(rep: SarReport, codes: list[str], daml: bool, prohibited_act: str) -> str:
    """The free-text 'reason for suspicion': codes first, then plain-language 5W+H (UKFIU guidance)."""
    head = " ".join(codes) if codes else "No glossary codes apply."
    parts = [head]
    if daml:
        parts.append(
            "DEFENCE REQUESTED (DAML). Prohibited act we seek a defence for: "
            + (prohibited_act or "[MLRO to state the act, e.g. paying away the funds, and the amount]")
            + "."
        )
    if rep.summary:
        parts.append(rep.summary)
    for s in SECTIONS:
        text = rep.narrative.get(s, "")
        if text:
            parts.append(f"{s.capitalize()}: {text}")
    return "\n\n".join(parts)


def build_nca_sar(
    db: Session,
    p: Principal,
    rep: SarReport,
    *,
    daml: bool = False,
    prohibited_act: str = "",
) -> NcaSar:
    """Map a report (already built for reader `p`) onto the NCA SAR Portal fields."""
    policy.require(p, "cases:read")
    subjects = [_subject(db, p, s, "main" if i == 0 else "associated") for i, s in enumerate(rep.subjects)]
    for s in subjects[1:]:
        s.reason_for_association = "Also a subject of this case (linked accounts or shared activity)"
    main = subjects[0] if subjects else None
    associated = subjects[1:]

    # External counterparties the narrative relies on become associated subjects (legal entity or person
    # unknown: the portal accepts the name and country only).
    for row in rep.evidence:
        if row.kind != "counterparty" or row.details.startswith(("restricted", "not found")):
            continue
        cpt = db.get(Counterparty, row.ref)
        if cpt is None or cpt.is_internal:
            continue
        associated.append(
            NcaSubject(
                role="associated",
                subject_type="legal_entity",
                reference=cpt.counterparty_id,
                entity_name=cpt.name,
                nationality=cpt.country,
                reason_for_association=row.note or "Counterparty in the suspicious transactions",
            )
        )

    txns = _transactions(db, p, rep)
    codes = glossary_codes(rep, subjects, daml)
    notes = [
        "Draft for the MLRO: the SAR Portal is filled in by a person; nothing is sent to the NCA.",
        f"Glossary codes from {GLOSSARY_SOURCE}; check against the current NCA booklet before filing.",
    ]
    if rep.recommendation != "draft_sar":
        notes.append(f"The case recommendation is '{rep.recommendation_text}', not a SAR.")
    if daml and not prohibited_act:
        notes.append("DAML requested but no prohibited act stated: the MLRO must add it.")
    if not p.pii_access:
        notes.append("Names and dates of birth are masked for this reader; a PII-cleared user must file.")
    accounts_seen = {t.subject_account for t in txns}
    for acc in sorted(accounts_seen):
        if main and acc not in main.accounts and not any(acc in s.accounts for s in associated):
            a = db.get(Account, acc)
            if a is not None:
                notes.append(f"Transactions on {acc} (customer {a.customer_id}) are included as evidence.")

    return NcaSar(
        banner=rep.banner,
        is_draft=True,
        generated_at=datetime.now(UTC).replace(tzinfo=None, microsecond=0),
        generated_for=p.user_id,
        reporter={
            "institution": REPORTER,
            "reporter_reference": rep.case_id,
            "contact_role": "Nominated Officer (MLRO)",
        },
        case_id=rep.case_id,
        source_report_id=rep.report_id,
        recommended_for_filing=rep.recommendation == "draft_sar",
        daml_requested=daml,
        prohibited_act=prohibited_act,
        glossary_codes=codes,
        glossary_meanings={c: GLOSSARY[c] for c in codes},
        main_subject=main,
        associated_subjects=associated,
        transactions=txns,
        total_gbp=round(sum(t.amount_gbp for t in txns), 2),
        reason_for_suspicion=_reason_text(rep, codes, daml, prohibited_act),
        notes=notes,
    )


def to_markdown(n: NcaSar) -> str:
    """Field-by-field view in the order of the SAR Portal, for copying into it."""
    lines = [
        f"> {n.banner}",
        "",
        f"# UK SAR (NCA SAR Portal fields) - DRAFT for {n.case_id}",
        "",
        f"Format {n.format_version} · from report {n.source_report_id} · "
        f"generated {n.generated_at:%Y-%m-%d %H:%M} UTC for {n.generated_for}",
        "",
        "## 1. Reporter",
        f"- Institution: {n.reporter['institution']}",
        f"- Your reference: {n.reporter['reporter_reference']}",
        f"- Contact: {n.reporter['contact_role']}",
        f"- Recommended for filing: {'yes' if n.recommended_for_filing else 'no'}",
        f"- Defence (DAML) requested: {'yes' if n.daml_requested else 'no'}",
    ]
    if n.daml_requested:
        lines.append(f"- Prohibited act: {n.prohibited_act or '[MLRO to complete]'}")
    lines += ["", "## 2. Glossary codes"]
    if n.glossary_codes:
        lines += [f"- `{c}`: {m}" for c, m in n.glossary_meanings.items()]
    else:
        lines.append("- No glossary codes apply.")
    lines += ["", "## 3. Main subject"]
    if n.main_subject:
        lines += _subject_md(n.main_subject)
    else:
        lines.append("- Not visible to this reader.")
    lines += ["", "## 4. Associated subjects"]
    if n.associated_subjects:
        for s in n.associated_subjects:
            lines += _subject_md(s) + [""]
    else:
        lines.append("- None.")
    lines += [
        "",
        f"## 5. Transactions ({len(n.transactions)}, total GBP {n.total_gbp:,.2f})",
        "",
        "| Ref | Date | Amount | GBP | Cr/Dr | Type | Subject account | Other party | Country |",
        "|---|---|---|---|---|---|---|---|---|",
    ]
    for t in n.transactions:
        lines.append(
            f"| {t.reference} | {t.date} | {t.amount:,.2f} {t.currency} | {t.amount_gbp:,.2f} | "
            f"{t.credit_debit} | {t.transaction_type} | {t.subject_account} | {t.other_party} | "
            f"{t.other_party_country} |"
        )
    lines += ["", "## 6. Reason for suspicion", "", n.reason_for_suspicion, "", "## Notes"]
    lines += [f"- {x}" for x in n.notes]
    return "\n".join(lines) + "\n"


def _subject_md(s: NcaSubject) -> list[str]:
    name = s.entity_name if s.subject_type == "legal_entity" else f"{s.surname}, {s.forenames}".strip(", ")
    out = [f"- **{name}** ({s.subject_type.replace('_', ' ')}, ref {s.reference})"]
    for label, value in (
        ("Date of birth", s.date_of_birth),
        ("Incorporated", s.incorporation_date),
        ("Nationality / country", s.nationality),
        ("Residence", s.country_of_residence),
        ("Occupation / business", s.occupation_or_business),
        ("Accounts", ", ".join(s.accounts)),
        ("PEP", "yes" if s.pep else ""),
        ("Reason for association", s.reason_for_association),
    ):
        if value:
            out.append(f"  - {label}: {value}")
    return out


def write(n: NcaSar, out_dir: Path) -> list[Path]:
    """`<case>_nca_sar.json` and `<case>_nca_sar.md` in `out_dir`."""
    out_dir.mkdir(parents=True, exist_ok=True)
    js = out_dir / f"{n.case_id}_nca_sar.json"
    js.write_text(n.model_dump_json(indent=2), encoding="utf-8")
    md = out_dir / f"{n.case_id}_nca_sar.md"
    md.write_text(to_markdown(n), encoding="utf-8")
    return [js, md]
