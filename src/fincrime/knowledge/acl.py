"""Document access control (decision D17 item 7), applied *inside* retrieval, never after generation.

A document carries `allowed_roles` (any one is enough) and `allowed_groups`, which narrow access:
- `region:<r>` / `bu:<b>`: the user's region / business unit must be one of those listed (or "all");
- `pep_clearance`: the user must hold PEP clearance.
The same rules run in two places that must always agree: `can_read` (BM25 side, validator, graph
documents) and `qdrant_filter` (vector side, evaluated by Qdrant before scoring).
"""

from __future__ import annotations

from typing import Any

from qdrant_client import models as qm

from fincrime.auth.tokens import Principal

ANY = "*"


def acl_payload(allowed_roles: list[str], allowed_groups: list[str]) -> dict[str, Any]:
    """Flatten a document's ACL into payload fields that Qdrant can filter on."""
    regions = [g.split(":", 1)[1] for g in allowed_groups if g.startswith("region:")]
    bus = [g.split(":", 1)[1] for g in allowed_groups if g.startswith("bu:")]
    return {
        "allowed_roles": list(allowed_roles),
        "regions": regions or [ANY],
        "business_units": bus or [ANY],
        "requires_pep_clearance": "pep_clearance" in allowed_groups,
    }


def can_read_payload(payload: dict[str, Any], p: Principal) -> bool:
    if not set(payload["allowed_roles"]) & set(p.roles):
        return False
    if p.region != "all" and not {p.region, ANY} & set(payload["regions"]):
        return False
    if p.business_unit != "all" and not {p.business_unit, ANY} & set(payload["business_units"]):
        return False
    return not (payload["requires_pep_clearance"] and not p.pep_clearance)


def can_read(allowed_roles: list[str], allowed_groups: list[str], p: Principal) -> bool:
    return can_read_payload(acl_payload(allowed_roles, allowed_groups), p)


def qdrant_filter(
    p: Principal,
    doc_types: list[str] | None = None,
    related_customer_id: str | None = None,
    include_superseded: bool = False,
) -> qm.Filter:
    must: list[qm.Condition] = [
        qm.FieldCondition(key="allowed_roles", match=qm.MatchAny(any=list(p.roles) or ["<none>"]))
    ]
    if p.region != "all":
        must.append(qm.FieldCondition(key="regions", match=qm.MatchAny(any=[p.region, ANY])))
    if p.business_unit != "all":
        must.append(qm.FieldCondition(key="business_units", match=qm.MatchAny(any=[p.business_unit, ANY])))
    if not p.pep_clearance:
        must.append(qm.FieldCondition(key="requires_pep_clearance", match=qm.MatchValue(value=False)))
    if doc_types:
        must.append(qm.FieldCondition(key="doc_type", match=qm.MatchAny(any=doc_types)))
    if related_customer_id:
        must.append(
            qm.FieldCondition(key="related_customer_ids", match=qm.MatchValue(value=related_customer_id))
        )
    if not include_superseded:
        must.append(qm.FieldCondition(key="status", match=qm.MatchValue(value="current")))
    return qm.Filter(must=must)
