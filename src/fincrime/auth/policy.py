"""Authorisation: RBAC decides what a user may do, ABAC decides which records they may see.

The data-access rules here mirror what Unity Catalog row filters and column masks would enforce
in the enterprise design (see docs/09_security.md).
"""

from __future__ import annotations

from typing import Any

from fincrime.auth.tokens import Principal

ROLE_PERMISSIONS: dict[str, set[str]] = {
    "analyst_l1": {
        "customers:read",
        "transactions:read",
        "alerts:read",
        "cases:read",
        "cases:create",
        "cases:investigate",
        "cases:decide_routine",  # close a false positive (not high risk), escalate, reject, ask for more
    },
    "analyst_l2": {
        "customers:read",
        "transactions:read",
        "alerts:read",
        "cases:read",
        "cases:create",
        "cases:investigate",
        "cases:decide_routine",
        "cases:decide",  # also: SAR draft maker, close a high-risk case
    },
    "mlro": {
        "customers:read",
        "transactions:read",
        "alerts:read",
        "cases:read",
        "cases:create",
        "cases:investigate",
        "cases:decide_routine",
        "cases:decide",
        "sar:approve",  # four-eyes checker on SAR drafts
        "audit:read",
    },
    "auditor": {"alerts:read", "cases:read", "audit:read"},
    "admin": {"audit:read", "users:read"},  # platform admin: no customer data (least privilege)
}


class PermissionDenied(Exception):
    pass


def permissions(p: Principal) -> set[str]:
    return set().union(*(ROLE_PERMISSIONS.get(r, set()) for r in p.roles)) if p.roles else set()


def require(p: Principal, permission: str) -> None:
    if permission not in permissions(p):
        raise PermissionDenied(f"missing permission {permission}")


def _scope_ok(p: Principal, region: str, business_unit: str) -> bool:
    return p.region in ("all", region) and p.business_unit in ("all", business_unit)


def can_see_customer(p: Principal, customer: Any) -> bool:
    if not _scope_ok(p, customer.region, customer.business_unit):
        return False
    return not (customer.is_pep and not p.pep_clearance)


def can_see_case(p: Principal, case: Any) -> bool:
    if not _scope_ok(p, case.region, case.business_unit):
        return False
    return not (case.classification == "restricted" and not p.pep_clearance)


def mask_name(name: str) -> str:
    return " ".join(w[0] + "*" * (len(w) - 1) if w else w for w in name.split(" "))


def customer_view(p: Principal, customer: Any) -> dict[str, Any]:
    """Customer fields the principal may see, with PII masked when they lack PII access."""
    data = {
        k: getattr(customer, k)
        for k in (
            "customer_id",
            "customer_type",
            "full_name",
            "date_of_birth",
            "incorporation_date",
            "nationality",
            "residence_country",
            "occupation",
            "segment",
            "region",
            "business_unit",
            "onboarding_date",
            "risk_rating",
            "is_pep",
        )
    }
    if not p.pii_access:
        data["full_name"] = mask_name(customer.full_name)
        data["date_of_birth"] = None
    return data


def customer_filter(p: Principal, model: Any) -> list[Any]:
    """SQLAlchemy WHERE clauses implementing the ABAC row filter on a Customer-like model."""
    clauses = []
    if p.region != "all":
        clauses.append(model.region == p.region)
    if p.business_unit != "all":
        clauses.append(model.business_unit == p.business_unit)
    if not p.pep_clearance:
        clauses.append(model.is_pep.is_(False))
    return clauses
