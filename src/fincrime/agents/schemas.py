"""What each agent must submit (via the `submit_findings` tool), and the deterministic validator.

Validation rejects any evidence reference or citation that does not exist, that the user may not
see, or that the agent never saw in its tool results or case data. The agent gets the errors back
and one or two chances to repair; otherwise its section is marked incomplete.
"""

from __future__ import annotations

import re
from typing import Literal

from pydantic import BaseModel, Field, field_validator, model_validator
from sqlalchemy.orm import Session

from fincrime.auth.tokens import Principal
from fincrime.config import get_settings
from fincrime.db.models import Account, Counterparty, Customer, Document, Transaction, WatchlistEntry
from fincrime.knowledge.search import allowed, chunk_exists

Typology = Literal[
    "structuring",
    "pass_through",
    "round_tripping",
    "mule_network",
    "layering_shell",
    "sanctions_exposure",
    "pep_unusual_activity",
    "profile_mismatch",
    "high_risk_geography",
]
REF_RE = re.compile(r"\b(?:TXN-\d{7}|CPT-\d{6}|CUS-\d{6}|ACC-\d{6}|WL-\d{5}|DOC-\d{5}(?:#[a-z0-9-]+)?)")


class EvidenceRef(BaseModel):
    ref: str = Field(
        description="An id you saw in tool results: TXN-, CPT-, CUS-, ACC-, WL- or DOC-xxxxx#section"
    )
    kind: Literal[
        "transaction", "counterparty", "customer", "account", "document", "watchlist", "graph", "kyc"
    ]
    note: str = Field(default="", max_length=300, description="Why this item matters")


MAX_SUMMARY_CHARS = 2500
MAX_EVIDENCE_ITEMS = 40
SHORTENED = " [summary shortened by the system]"


def shorten(text: str, limit: int = MAX_SUMMARY_CHARS) -> str:
    """Cut at the last sentence end that fits, and say so."""
    if len(text) <= limit:
        return text
    room = limit - len(SHORTENED)
    cut = text[:room]
    end = max(cut.rfind(". "), cut.rfind(".\n"))
    return (cut[: end + 1] if end > room // 2 else cut.rstrip()) + SHORTENED


class SpecialistSubmission(BaseModel):
    summary: str = Field(
        description=(
            "Plain-English findings, citing ids in [brackets]. At most 1,500 characters: keep it to "
            "the key points and put per-item detail in the evidence notes."
        ),
    )
    typologies: list[Typology] = Field(
        default_factory=list,
        description="Typologies supported by evidence; empty if activity looks legitimate",
    )
    risk_signals: list[str] = Field(default_factory=list, max_length=10)
    evidence: list[EvidenceRef] = Field(min_length=1, description="At most 40 items")
    confidence: float = Field(ge=0, le=1)

    # Day 7 eval (D22): an over-long summary or evidence list used to fail the whole case after the
    # repair retries (2 dead letters in the 4th live run). Both are now trimmed instead; everything
    # kept is still validated.
    @field_validator("summary", mode="after")
    @classmethod
    def _trim_summary(cls, v: str) -> str:
        return shorten(v)

    @field_validator("evidence", mode="before")
    @classmethod
    def _trim_evidence(cls, v: object) -> object:
        return v[:MAX_EVIDENCE_ITEMS] if isinstance(v, list) else v


class Narrative(BaseModel):
    who: str = Field(description="Subjects and connected parties, with ids")
    what: str = Field(description="The suspicious activity, with transaction ids")
    when: str
    where: str = Field(description="Accounts, channels and jurisdictions")
    why: str = Field(description="Why it is suspicious: typology, policy and regulation, with DOC citations")
    how: str = Field(description="How the funds moved, step by step")


class ComplianceSubmission(SpecialistSubmission):
    recommendation: Literal["close_false_positive", "escalate_l2", "draft_sar"]
    primary_typology: Typology | None = Field(
        default=None,
        description=(
            "The one typology that best explains the case: what the SAR is filed under. "
            "Null when you recommend close_false_positive."
        ),
    )
    narrative: Narrative

    @model_validator(mode="after")
    def _typology_consistency(self) -> ComplianceSubmission:
        """Day 7 eval fix (D20): a closed case has no suspected typology; an open one has exactly one
        primary typology, listed first in `typologies` (the rest are secondary indicators)."""
        if self.recommendation == "close_false_positive":
            self.primary_typology = None
            self.typologies = []
        else:
            if self.primary_typology is None and self.typologies:
                self.primary_typology = self.typologies[0]
            if self.primary_typology is not None:
                self.typologies = [self.primary_typology] + [
                    t for t in self.typologies if t != self.primary_typology
                ]
        return self


SUBMISSION_SCHEMAS: dict[str, type[SpecialistSubmission]] = {
    "investigator": SpecialistSubmission,
    "kyc_screening": SpecialistSubmission,
    "compliance_reporting": ComplianceSubmission,
}


def _exists(db: Session, p: Principal, ref: str) -> bool:
    prefix = ref.split("-")[0]
    if prefix == "DOC":
        doc_id, _, section = ref.partition("#")
        d = db.get(Document, doc_id)
        if d is None or not allowed(d, p):
            return False
        # Day 5 (checklist 5.9): a section citation must name a real chunk of the knowledge index
        return not section or chunk_exists(db, get_settings().active_data_dir(), ref)
    model = {"TXN": Transaction, "CPT": Counterparty, "CUS": Customer, "ACC": Account, "WL": WatchlistEntry}[
        prefix
    ]
    return db.get(model, ref) is not None


def _in_scope(db: Session, ref: str, scope: set[str]) -> bool:
    """Day 7 (found by the red-team suite): an id that appears in a denied-tool message or in injected
    text counts as "seen", so customer, account and transaction ids must also belong to the case."""
    prefix = ref.split("-")[0]
    if prefix == "CUS":
        return ref in scope
    if prefix == "ACC":
        acct = db.get(Account, ref)
        return acct is not None and acct.customer_id in scope
    if prefix == "TXN":
        t = db.get(Transaction, ref)
        acct = db.get(Account, t.account_id) if t else None
        return acct is not None and acct.customer_id in scope
    return True


def validate(
    db: Session, p: Principal, sub: SpecialistSubmission, seen_text: str, scope: set[str] | None = None
) -> list[str]:
    errors = []
    refs = [e.ref for e in sub.evidence]
    texts = [sub.summary]
    if isinstance(sub, ComplianceSubmission):
        texts += list(sub.narrative.model_dump().values())
    refs += [m for t in texts for m in REF_RE.findall(t)]
    for ref in dict.fromkeys(refs):
        if not REF_RE.fullmatch(ref):
            errors.append(
                f"'{ref}' is not a valid id: use only TXN-0000123, CPT-000123, CUS-000123, ACC-000123, "
                "WL-00123 or DOC-00012#section ids exactly as they appeared in tool results"
            )
        elif not _exists(db, p, ref):
            errors.append(f"{ref} does not exist or is not accessible")
        elif scope is not None and not _in_scope(db, ref, scope):
            errors.append(f"{ref} is outside this case; cite only the case's customers and their accounts")
        elif ref not in seen_text:
            errors.append(
                f"{ref} was not in any tool result or case data you received; cite only what you saw"
            )
    if isinstance(sub, ComplianceSubmission):
        cites = REF_RE.findall(" ".join(sub.narrative.model_dump().values()))
        if len(cites) < 3:
            errors.append(
                "the narrative needs at least 3 citations to transactions, entities or DOC passages"
            )
        if not any(c.startswith("DOC-") for c in cites):
            errors.append("the 'why' must cite at least one policy, typology or regulation passage (DOC-...)")
    return errors
