"""SQLAlchemy models for the synthetic bank data (see docs/12_data_schema.md)."""

from __future__ import annotations

from datetime import date, datetime

from sqlalchemy import JSON, Boolean, Date, DateTime, Float, ForeignKey, Integer, String, Text
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column


class Base(DeclarativeBase):
    pass


class Customer(Base):
    __tablename__ = "customers"
    customer_id: Mapped[str] = mapped_column(String, primary_key=True)
    customer_type: Mapped[str] = mapped_column(String)  # individual | business
    full_name: Mapped[str] = mapped_column(String)  # PII
    date_of_birth: Mapped[date | None] = mapped_column(Date, nullable=True)  # PII
    incorporation_date: Mapped[date | None] = mapped_column(Date, nullable=True)
    nationality: Mapped[str] = mapped_column(String)  # or country of incorporation
    residence_country: Mapped[str] = mapped_column(String)
    occupation: Mapped[str] = mapped_column(String)  # occupation or industry
    segment: Mapped[str] = mapped_column(String)  # retail | sme | corporate | private_banking
    region: Mapped[str] = mapped_column(String, index=True)  # ABAC attribute
    business_unit: Mapped[str] = mapped_column(String, index=True)  # ABAC attribute
    onboarding_date: Mapped[date] = mapped_column(Date)
    risk_rating: Mapped[str] = mapped_column(String)
    is_pep: Mapped[bool] = mapped_column(Boolean, default=False)
    address_id: Mapped[str] = mapped_column(String, index=True)


class Account(Base):
    __tablename__ = "accounts"
    account_id: Mapped[str] = mapped_column(String, primary_key=True)
    customer_id: Mapped[str] = mapped_column(ForeignKey("customers.customer_id"), index=True)
    account_type: Mapped[str] = mapped_column(String)
    currency: Mapped[str] = mapped_column(String)
    opened_date: Mapped[date] = mapped_column(Date)
    closed_date: Mapped[date | None] = mapped_column(Date, nullable=True)
    branch_country: Mapped[str] = mapped_column(String)
    status: Mapped[str] = mapped_column(String)
    expected_monthly_volume: Mapped[float] = mapped_column(Float)


class Counterparty(Base):
    __tablename__ = "counterparties"
    counterparty_id: Mapped[str] = mapped_column(String, primary_key=True)
    name: Mapped[str] = mapped_column(String)
    country: Mapped[str] = mapped_column(String)
    bank_country: Mapped[str] = mapped_column(String)
    is_internal: Mapped[bool] = mapped_column(Boolean, default=False)
    linked_account_id: Mapped[str | None] = mapped_column(String, nullable=True)


class Transaction(Base):
    __tablename__ = "transactions"
    txn_id: Mapped[str] = mapped_column(String, primary_key=True)
    account_id: Mapped[str] = mapped_column(ForeignKey("accounts.account_id"), index=True)
    counterparty_id: Mapped[str] = mapped_column(ForeignKey("counterparties.counterparty_id"), index=True)
    timestamp: Mapped[datetime] = mapped_column(DateTime, index=True)
    direction: Mapped[str] = mapped_column(String)  # in | out
    amount: Mapped[float] = mapped_column(Float)
    currency: Mapped[str] = mapped_column(String)
    amount_usd: Mapped[float] = mapped_column(Float)
    channel: Mapped[str] = mapped_column(String)
    country: Mapped[str] = mapped_column(String)
    reference: Mapped[str] = mapped_column(Text)
    # Ground truth for evaluation only. Never exposed through the API or to agents.
    pattern_label: Mapped[str] = mapped_column(String, default="none")
    pattern_group_id: Mapped[str | None] = mapped_column(String, nullable=True)


class KYCProfile(Base):
    __tablename__ = "kyc_profiles"
    kyc_id: Mapped[str] = mapped_column(String, primary_key=True)
    customer_id: Mapped[str] = mapped_column(ForeignKey("customers.customer_id"), index=True)
    review_date: Mapped[date] = mapped_column(Date)
    source_of_funds: Mapped[str] = mapped_column(String)
    source_of_wealth: Mapped[str] = mapped_column(String)
    expected_activity: Mapped[str] = mapped_column(Text)
    id_document_type: Mapped[str] = mapped_column(String)
    id_verified: Mapped[bool] = mapped_column(Boolean)
    ubo_ids: Mapped[list] = mapped_column(JSON, default=list)
    notes: Mapped[str] = mapped_column(Text)
    next_review_due: Mapped[date] = mapped_column(Date)


class CustomerRelationship(Base):
    __tablename__ = "customer_relationships"
    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    from_customer_id: Mapped[str] = mapped_column(String, index=True)
    to_customer_id: Mapped[str] = mapped_column(String, index=True)
    relationship_type: Mapped[str] = mapped_column(String)


class WatchlistEntry(Base):
    __tablename__ = "watchlist_entries"
    entry_id: Mapped[str] = mapped_column(String, primary_key=True)
    list_type: Mapped[str] = mapped_column(String)  # sanctions | pep
    name: Mapped[str] = mapped_column(String)
    aliases: Mapped[list] = mapped_column(JSON, default=list)
    country: Mapped[str] = mapped_column(String)
    date_of_birth: Mapped[date | None] = mapped_column(Date, nullable=True)
    program: Mapped[str] = mapped_column(String)


class Alert(Base):
    __tablename__ = "alerts"
    alert_id: Mapped[str] = mapped_column(String, primary_key=True)
    customer_id: Mapped[str] = mapped_column(ForeignKey("customers.customer_id"), index=True)
    rule_id: Mapped[str] = mapped_column(String)
    triggered_at: Mapped[datetime] = mapped_column(DateTime)
    txn_ids: Mapped[list] = mapped_column(JSON, default=list)
    severity: Mapped[str] = mapped_column(String)
    status: Mapped[str] = mapped_column(String, default="open")


class Case(Base):
    __tablename__ = "cases"
    case_id: Mapped[str] = mapped_column(String, primary_key=True)
    alert_ids: Mapped[list] = mapped_column(JSON, default=list)
    subject_customer_ids: Mapped[list] = mapped_column(JSON, default=list)
    assigned_to: Mapped[str | None] = mapped_column(String, nullable=True)
    status: Mapped[str] = mapped_column(String, default="new")
    region: Mapped[str] = mapped_column(String)
    business_unit: Mapped[str] = mapped_column(String)
    classification: Mapped[str] = mapped_column(String, default="confidential")
    state_json: Mapped[dict] = mapped_column(JSON, default=dict)
    created_by: Mapped[str | None] = mapped_column(String, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime)
    updated_at: Mapped[datetime] = mapped_column(DateTime)


class Document(Base):
    __tablename__ = "documents"
    doc_id: Mapped[str] = mapped_column(String, primary_key=True)
    doc_type: Mapped[str] = mapped_column(
        String
    )  # regulation | policy | typology | past_case | adverse_media
    title: Mapped[str] = mapped_column(String)
    source: Mapped[str] = mapped_column(String)
    version: Mapped[str] = mapped_column(String)
    status: Mapped[str] = mapped_column(String, default="current")  # current | superseded
    effective_date: Mapped[date] = mapped_column(Date)
    path: Mapped[str] = mapped_column(String)  # relative to the data directory
    related_customer_ids: Mapped[list] = mapped_column(JSON, default=list)
    classification: Mapped[str] = mapped_column(String)
    allowed_roles: Mapped[list] = mapped_column(JSON, default=list)
    allowed_groups: Mapped[list] = mapped_column(JSON, default=list)
    jurisdiction: Mapped[str] = mapped_column(String)


class User(Base):
    """Mock Entra ID identities used by the local token issuer."""

    __tablename__ = "users"
    user_id: Mapped[str] = mapped_column(String, primary_key=True)  # Entra 'oid'
    display_name: Mapped[str] = mapped_column(String)
    email: Mapped[str] = mapped_column(String)
    roles: Mapped[list] = mapped_column(JSON, default=list)
    region: Mapped[str] = mapped_column(String)  # 'all' or a region
    business_unit: Mapped[str] = mapped_column(String)  # 'all' or a business unit
    pii_access: Mapped[bool] = mapped_column(Boolean, default=False)
    pep_clearance: Mapped[bool] = mapped_column(Boolean, default=False)


class AuditLog(Base):
    """Append-only, hash-chained audit trail. Rows are never updated or deleted."""

    __tablename__ = "audit_log"
    audit_id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    ts: Mapped[datetime] = mapped_column(DateTime)
    actor_type: Mapped[str] = mapped_column(String)  # user | agent | system
    actor_id: Mapped[str] = mapped_column(String)
    on_behalf_of: Mapped[str | None] = mapped_column(String, nullable=True)
    action: Mapped[str] = mapped_column(String)
    tool: Mapped[str | None] = mapped_column(String, nullable=True)
    params_hash: Mapped[str | None] = mapped_column(String, nullable=True)
    case_id: Mapped[str | None] = mapped_column(String, nullable=True)
    resource_ids: Mapped[list] = mapped_column(JSON, default=list)
    outcome: Mapped[str] = mapped_column(String)  # success | denied | error
    model: Mapped[str | None] = mapped_column(String, nullable=True)
    prompt_version: Mapped[str | None] = mapped_column(String, nullable=True)
    trace_id: Mapped[str | None] = mapped_column(String, nullable=True)
    prev_hash: Mapped[str] = mapped_column(String)
    hash: Mapped[str] = mapped_column(String)


class IdempotencyKey(Base):
    __tablename__ = "idempotency_keys"
    key: Mapped[str] = mapped_column(String, primary_key=True)
    user_id: Mapped[str] = mapped_column(String)
    request_hash: Mapped[str] = mapped_column(String)
    response_json: Mapped[dict] = mapped_column(JSON)
    created_at: Mapped[datetime] = mapped_column(DateTime)


class DeadLetter(Base):
    """Cases the orchestrator could not finish after all fallbacks ("needs manual investigation")."""

    __tablename__ = "dead_letters"
    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    case_id: Mapped[str] = mapped_column(String, index=True)
    stage: Mapped[str] = mapped_column(String)  # graph node where it failed
    error: Mapped[str] = mapped_column(Text)
    resumable: Mapped[bool] = mapped_column(Boolean, default=True)  # True: `fincrime run --resume`
    status: Mapped[str] = mapped_column(String, default="open")  # open | resolved
    created_by: Mapped[str | None] = mapped_column(String, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime)


class Feedback(Base):
    """Day 8: analyst satisfaction rating of a case's AI output (business KPI in docs/01)."""

    __tablename__ = "feedback"
    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    case_id: Mapped[str] = mapped_column(String, index=True)
    user_id: Mapped[str] = mapped_column(String)
    rating: Mapped[int] = mapped_column(Integer)  # 1-5
    comment: Mapped[str] = mapped_column(Text, default="")
    created_at: Mapped[datetime] = mapped_column(DateTime)
