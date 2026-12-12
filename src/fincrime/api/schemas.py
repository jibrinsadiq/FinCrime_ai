"""API response and request models. Evaluation-only fields (pattern labels) are deliberately absent."""

from __future__ import annotations

from datetime import date, datetime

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
