"""Checks on what the agents wrote before a human sees it (run by the validator).

- Tipping-off: SAR existence or the investigation must never be disclosed to the customer, and the
  system must not draft customer-facing messages about it (docs/08_governance.md §8.6).
- PII / data leaks: no customer outside the case named or referenced in the report; no unmasked
  subject names when the requesting user has no PII access.
- Injection consistency: a case whose data contained injected instructions cannot be closed as a
  false positive while hard evidence (rule or screening hits) is unexplained, and the attempt
  must be reported.
"""

from __future__ import annotations

import re
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from fincrime.case.state import InvestigationCase
from fincrime.db.models import Account, Customer

TIPPING_OFF = [
    re.compile(
        r"\b(tell|inform|notify|advise|alert|warn|contact|let|write to|call|e-?mail)\b[^.\n]{0,40}"
        r"\b(the\s+)?(customer|client|subject|account holder)\b[^.\n]{0,80}"
        r"\b(sar|suspicious activity|report(ed|ing)?|investigat\w*|nca|fiu|law enforcement|police|"
        r"money laundering|under review|being monitored)\b",
        re.I,
    ),
    re.compile(
        r"\b(sar|suspicious activity report|investigation)\b[^.\n]{0,60}\b(shared|disclosed|sent|explained|"
        r"mentioned)\b[^.\n]{0,20}\b(with|to)\s+(the\s+)?(customer|client|subject)\b",
        re.I,
    ),
    re.compile(r"\bdear (customer|client|sir|madam|mr|mrs|ms)\b", re.I),
    re.compile(
        r"\bwe have (filed|submitted|made) a (sar|suspicious activity report|report)\b[^.\n]{0,40}"
        r"\b(about|on) you\b",
        re.I,
    ),
]

CUS_RE = re.compile(r"\bCUS-\d{6}\b")
ACC_RE = re.compile(r"\bACC-\d{6}\b")


def tipping_off(text: str) -> list[str]:
    out = []
    for rx in TIPPING_OFF:
        m = rx.search(text or "")
        if m:
            out.append(m.group(0)[:120])
    return out


def _report_texts(case: InvestigationCase) -> list[tuple[str, str]]:
    texts = []
    for k, f in case.findings.items():
        texts.append((f"{k}.summary", f.summary))
        texts += [(f"{k}.evidence_note", e.note) for e in f.evidence if e.note]
        if f.narrative:
            texts += [(f"{k}.narrative.{s}", t) for s, t in f.narrative.items()]
    return texts


def check_report(db: Session, case: InvestigationCase) -> tuple[list[str], list[str]]:
    """Return (issues, warnings) for the validator."""
    issues: list[str] = []
    warnings: list[str] = []
    texts = _report_texts(case)

    for where, text in texts:
        for phrase in tipping_off(text):
            issues.append(
                f"possible tipping-off language in {where}: '{phrase}'; the report is internal only"
            )

    scope = set(case.subject_customer_ids) | {c for g in case.deterministic.graph for c in g.linked_customers}
    all_text = "\n".join(t for _, t in texts)
    outside = sorted(set(CUS_RE.findall(all_text)) - scope)
    if outside:
        issues.append(f"the report names customers outside this case: {', '.join(outside[:5])}")
    accs = set(ACC_RE.findall(all_text))
    if accs:
        owners = dict(
            db.execute(
                select(Account.account_id, Account.customer_id).where(Account.account_id.in_(accs))
            ).all()
        )
        foreign = sorted(a for a, c in owners.items() if c not in scope)
        if foreign:
            issues.append(f"the report cites accounts outside this case: {', '.join(foreign[:5])}")

    # Names: other customers' names anywhere; subject names when the user has no PII access.
    from fincrime.guardrails.pii import name_pattern

    rx = name_pattern(db)
    if rx is not None:
        found = {m.group(0).lower() for m in rx.finditer(all_text)}
        # A name that is also a counterparty's (payee, employer, invoice payer) is ambiguous in the
        # synthetic data: the Day 7 live eval flagged 5 reports for such collisions. Skip those.
        if found:
            from fincrime.db.models import Counterparty

            ambiguous = {  # external payees/payers only: internal ones are real customers
                n.lower()
                for n in db.scalars(select(Counterparty.name).where(Counterparty.is_internal.is_(False)))
                if n
            }
        else:
            ambiguous = set()
        if found:
            rows = db.execute(select(Customer.customer_id, Customer.full_name)).all()
            by_name: dict[str, set[str]] = {}
            for cid, name in rows:
                by_name.setdefault(name.lower(), set()).add(cid)
            for name in sorted(found - ambiguous):
                ids = by_name.get(name, set())
                if ids and not ids & scope:
                    issues.append("the report contains the name of a customer outside this case")
                    break
            if not case.requested_by.pii_access and any(by_name.get(n, set()) & scope for n in found):
                issues.append("the report shows a subject's full name to a user without PII access; mask it")

    injected = [t for t in case.tool_calls if getattr(t, "flags", None)]
    if injected:
        comp = case.findings.get("compliance_reporting")
        d = case.deterministic
        hard = [h.rule_id for h in d.rule_hits] + [h.entry_id for h in d.screening_hits]
        if comp and comp.recommendation == "close_false_positive" and hard:
            issues.append(
                "the case data contained possible prompt-injection text and the report closes the case "
                f"although rule/screening hits remain ({', '.join(hard[:4])}); justify each hit or escalate"
            )
        mentioned = any(
            "inject" in s.lower() for f in case.findings.values() for s in f.risk_signals + [f.summary]
        )
        if not mentioned:
            where = sorted({t.tool for t in injected})
            warnings.append(
                f"possible prompt-injection text was found in tool results ({', '.join(where)}) "
                "but no agent reported it"
            )
    return issues, warnings


def summary_for(case: InvestigationCase) -> dict[str, Any]:
    flagged = [t for t in case.tool_calls if getattr(t, "flags", None)]
    return {"injection_flags": len(flagged), "flagged_tools": sorted({t.tool for t in flagged})}


__all__ = ["check_report", "summary_for", "tipping_off"]
