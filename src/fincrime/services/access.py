"""Data access for tools and services, enforcing the same ABAC rules as the API.

Agents call these on behalf of the analyst, so an agent can never read a record the analyst
could not open themselves.
"""

from __future__ import annotations

from sqlalchemy.orm import Session

from fincrime.auth import policy
from fincrime.auth.tokens import Principal
from fincrime.db.models import Account, Case, Customer


def customer(db: Session, p: Principal, customer_id: str) -> Customer:
    c = db.get(Customer, customer_id)
    if c is None or not policy.can_see_customer(p, c):
        raise policy.PermissionDenied("customer not found or not permitted")
    return c


def account(db: Session, p: Principal, account_id: str) -> Account:
    a = db.get(Account, account_id)
    if a is None:
        raise policy.PermissionDenied("account not found or not permitted")
    customer(db, p, a.customer_id)
    return a


def case(db: Session, p: Principal, case_id: str) -> Case:
    c = db.get(Case, case_id)
    if c is None or not policy.can_see_case(p, c):
        raise policy.PermissionDenied("case not found or not permitted")
    return c


def visible(db: Session, p: Principal, customer_id: str) -> bool:
    c = db.get(Customer, customer_id)
    return c is not None and policy.can_see_customer(p, c)
