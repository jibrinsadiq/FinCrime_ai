"""API response and request models. Evaluation-only fields (pattern labels) are deliberately absent."""

from __future__ import annotations

from datetime import date, datetime
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field


class _Out(BaseModel):
    model_config = ConfigDict(from_attributes=True)


class CustomerOut(_Out):
    customer_id: str
    customer_type: str
    full_name: str
    date_of_birth: date | None
    incorporation_date: date | None
    nationality: str
    residence_country: str
    occupation: str
    segment: str
    region: str
    business_unit: str
    onboarding_date: date
    risk_rating: str
    is_pep: bool
    account_ids: list[str] = []


class TransactionOut(_Out):
    txn_id: str
    account_id: str
    counterparty_id: str
    timestamp: datetime
    direction: str
    amount: float
    currency: str
    amount_usd: float
    channel: str
    country: str
    reference: str


class AlertOut(_Out):
    alert_id: str
    customer_id: str
    rule_id: str
    triggered_at: datetime
    txn_ids: list[str]
    severity: str
    status: str


class CaseOut(_Out):
    case_id: str
    alert_ids: list[str]
    subject_customer_ids: list[str]
    assigned_to: str | None
    status: str
    region: str
    business_unit: str
    classification: str
    created_by: str | None
    created_at: datetime
    updated_at: datetime


class CaseCreate(BaseModel):
    alert_ids: list[str] = Field(min_length=1, max_length=50)


class MeOut(BaseModel):
    user_id: str
    name: str
    roles: list[str]
    region: str
    business_unit: str
    pii_access: bool
    pep_clearance: bool
    permissions: list[str]


class DecisionIn(BaseModel):
    decision: Literal["approve", "reject", "more_info"]
    reason: str = Field(
        default="",
        max_length=2000,
        description="Required for reject, more_info (the question) and closing a false positive",
    )


class RunOut(BaseModel):
    case_id: str
    status: str
    awaiting_approval: bool
    pause: dict[str, Any] | None = None  # open approval pause: stage (review | mlro), recommendation ...
    approvals: list[dict[str, Any]] = []
    next: list[str] = []
    error: str | None = None
    risk: dict[str, Any] | None = None
    routing: list[dict[str, Any]] = []
    findings: dict[str, dict[str, Any]] = {}
    recommendation: str | None = None
    narrative: dict[str, str] | None = None
    validation: dict[str, Any] | None = None
    budget: dict[str, Any] = {}
    errors: list[str] = []
    events: list[dict[str, Any]] = []
