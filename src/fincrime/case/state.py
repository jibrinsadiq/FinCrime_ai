"""The shared InvestigationCase state (docs/05_memory_state.md).

All agents read from and write to this one typed object. Deterministic findings are filled in
before any agent runs, so agents reason over facts instead of recomputing them. Each agent writes
only its own entry in `findings`.
"""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any, Literal

from pydantic import BaseModel, Field

AgentName = Literal["supervisor", "investigator", "kyc_screening", "compliance_reporting"]
CaseStatus = Literal[
    "new", "in_analysis", "awaiting_approval", "awaiting_mlro", "closed", "escalated", "sar_drafted", "failed"
]


def _now() -> datetime:
    return datetime.now(UTC).replace(tzinfo=None, microsecond=0)


class UserContext(BaseModel):
    user_id: str
    roles: list[str]
    region: str
    business_unit: str
    pii_access: bool
    pep_clearance: bool


class RuleHit(BaseModel):
    rule_id: str
    account_id: str
    description: str
    txn_ids: list[str] = []
    severity: str = "medium"
    counterparty_ids: list[str] = []  # external counterparties of txn_ids (cite them as CPT- evidence)


class ScreeningHit(BaseModel):
    screened_name: str
    screened_id: str  # customer or counterparty id
    entry_id: str
    list_type: str  # sanctions | pep
    matched_name: str
    score: float
    country: str | None = None
    program: str | None = None


class GraphMetrics(BaseModel):
    customer_id: str
    nodes: int = 0
    edges: int = 0
    cycles: list[list[str]] = []
    fan_in: int = 0
    fan_out: int = 0
    risk_paths: list[list[str]] = []
    linked_customers: list[str] = []


class RiskFactor(BaseModel):
    """One SHAP contribution: positive pushes the score up, negative down (log-odds)."""

    feature: str
    value: float
    shap: float
    description: str = ""


class RiskScore(BaseModel):
    score: float  # 0-100
    tier: Literal["low", "medium", "high"]
    model_version: str
    top_factors: list[str] = []
    # Day 6: XGBoost model details (absent for the heuristic fallback)
    probability: float | None = None
    scored_account_id: str | None = None
    scored_month: str | None = None
    shap_base_value: float | None = None
    shap_factors: list[RiskFactor] = []
    override: str | None = None
    thresholds: dict[str, float] | None = None


class DeterministicFindings(BaseModel):
    rule_hits: list[RuleHit] = []
    screening_hits: list[ScreeningHit] = []
    graph: list[GraphMetrics] = []
    kyc_gaps: list[str] = []


class EvidenceItem(BaseModel):
    ref: str  # TXN-..., CPT-..., CUS-..., DOC-...#section, WL-..., graph path
    kind: Literal[
        "transaction", "counterparty", "customer", "account", "document", "watchlist", "graph", "kyc"
    ]
    note: str = ""
    source_agent: str | None = None


class AgentFinding(BaseModel):
    agent: str
    summary: str
    typologies: list[str] = []
    primary_typology: str | None = None  # Compliance & Reporting only: what the SAR is filed under
    risk_signals: list[str] = []
    evidence: list[EvidenceItem] = []
    confidence: float = Field(ge=0, le=1, default=0.5)
    recommendation: str | None = None
    narrative: dict[str, str] | None = None  # 5W+H sections (Compliance & Reporting)
    complete: bool = True
    error: str | None = None
    prompt_version: str | None = None
    model: str | None = None


class RoutingDecision(BaseModel):
    next: list[str]
    reason: str
    source: Literal["triage", "llm", "fallback_table", "guard", "validator", "reviewer"] = "llm"
    round: int = 0
    at: datetime = Field(default_factory=_now)


class ValidationResult(BaseModel):
    passed: bool
    issues: list[str] = []  # must be fixed (one repair pass), otherwise flagged to the human
    warnings: list[str] = []  # shown to the human, no repair


class HumanDecision(BaseModel):
    decision: Literal["approve", "reject", "more_info"]
    user_id: str
    reason: str = ""
    stage: Literal["review", "mlro"] = "review"  # mlro = four-eyes checker on a SAR draft
    roles: list[str] = []
    at: datetime = Field(default_factory=_now)


class ToolCallRecord(BaseModel):
    agent: str
    tool: str
    params: dict[str, Any]
    idempotency_key: str
    status: Literal["success", "denied", "error", "cached"]
    latency_ms: float = 0
    error: str | None = None
    param_digests: dict[str, str] = {}  # fingerprints of redacted params (evaluation only)
    flags: list[str] = []  # guardrail flags, e.g. possible_prompt_injection:<pattern>
    at: datetime = Field(default_factory=_now)


class BudgetUsage(BaseModel):
    steps: int = 0
    tool_calls: int = 0
    input_tokens: int = 0
    output_tokens: int = 0
    elapsed_s: float = 0


class ErrorRecord(BaseModel):
    where: str
    message: str
    at: datetime = Field(default_factory=_now)


class InvestigationCase(BaseModel):
    case_id: str
    alert_ids: list[str]
    subject_customer_ids: list[str]
    account_ids: list[str] = []
    status: CaseStatus = "new"
    requested_by: UserContext
    deterministic: DeterministicFindings = Field(default_factory=DeterministicFindings)
    risk: RiskScore | None = None
    plan: list[RoutingDecision] = []
    findings: dict[str, AgentFinding] = {}
    evidence: list[EvidenceItem] = []
    report: dict[str, Any] | None = None
    validation: ValidationResult | None = None
    human_decision: HumanDecision | None = None  # the latest decision
    approvals: list[HumanDecision] = []  # every decision, in order (maker, checker, more_info ...)
    tool_calls: list[ToolCallRecord] = []
    budget: BudgetUsage = Field(default_factory=BudgetUsage)
    errors: list[ErrorRecord] = []

    def brief(self) -> dict[str, Any]:
        """Compact view handed to agents (context minimisation: no raw transaction lists)."""
        d = self.deterministic
        return {
            "case_id": self.case_id,
            "alert_ids": self.alert_ids,
            "subject_customer_ids": self.subject_customer_ids,
            "account_ids": self.account_ids,
            "rule_hits": [
                {
                    "rule": h.rule_id,
                    "account_id": h.account_id,
                    "description": h.description,
                    "txn_count": len(h.txn_ids),
                    "txn_ids": h.txn_ids[:8],
                    "counterparty_ids": h.counterparty_ids[:8],
                }
                for h in d.rule_hits
            ],
            "screening_hits": [
                f"{h.screened_id} '{h.screened_name}' ~ {h.list_type} {h.entry_id} "
                f"'{h.matched_name}' score {h.score:.0f}"
                for h in d.screening_hits
            ],
            "graph": [
                g.model_dump(
                    include={"customer_id", "cycles", "fan_in", "fan_out", "risk_paths", "linked_customers"}
                )
                for g in d.graph
            ],
            "kyc_gaps": d.kyc_gaps,
            "risk": self.risk.model_dump() if self.risk else None,
            "findings": {
                k: v.model_dump(include={"summary", "typologies", "risk_signals", "recommendation"})
                for k, v in self.findings.items()
            },
        }
