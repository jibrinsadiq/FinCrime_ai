from __future__ import annotations

import uuid

from sqlalchemy import select

from fincrime.db.models import Account, Alert, AuditLog, Customer


def _customer(db, **where):
    q = select(Customer)
    for k, v in where.items():
        q = q.where(getattr(Customer, k) == v)
    return db.scalars(q.limit(1)).first()


def test_health_and_auth_required(client):
    assert client.get("/health").json() == {"status": "ok"}
    assert client.get("/me").status_code == 401
    assert client.get("/me", headers={"Authorization": "Bearer nonsense"}).status_code == 401


def test_me(client, auth):
    body = client.get("/me", headers=auth("USR-004")).json()
    assert body["roles"] == ["mlro"] and "sar:approve" in body["permissions"]


def test_region_filter_and_pii_mask(client, auth, db):
    north = _customer(db, region="north", business_unit="personal_banking", is_pep=False)
    south = _customer(db, region="south", business_unit="personal_banking", is_pep=False)
    r = client.get(f"/customers/{north.customer_id}", headers=auth("USR-001"))
    assert r.status_code == 200
    assert r.json()["full_name"] != north.full_name and "*" in r.json()["full_name"]
    assert r.json()["date_of_birth"] is None
    assert client.get(f"/customers/{south.customer_id}", headers=auth("USR-001")).status_code == 403
    full = client.get(f"/customers/{north.customer_id}", headers=auth("USR-003")).json()
    assert full["full_name"] == north.full_name


def test_pep_needs_clearance(client, auth, db):
    pep = _customer(db, is_pep=True)
    assert client.get(f"/customers/{pep.customer_id}", headers=auth("USR-003")).status_code == 403
    assert client.get(f"/customers/{pep.customer_id}", headers=auth("USR-004")).status_code == 200


def test_admin_cannot_read_customer_data(client, auth, db):
    c = _customer(db)
    assert client.get(f"/customers/{c.customer_id}", headers=auth("USR-006")).status_code == 403


def test_transactions_hide_ground_truth_labels(client, auth, golden):
    g = next(x for x in golden if x["pattern"] == "structuring")
    r = client.get(f"/accounts/{g['primary_account_ids'][0]}/transactions", headers=auth("USR-004"))
    assert r.status_code == 200 and r.json()
    assert all("pattern_label" not in t and "pattern_group_id" not in t for t in r.json())


def test_alerts_are_row_filtered(client, auth, db):
    rows = client.get("/alerts?limit=500", headers=auth("USR-001")).json()
    ids = {r["customer_id"] for r in rows}
    for cid in ids:
        c = db.get(Customer, cid)
        assert c.region == "north" and c.business_unit == "personal_banking" and not c.is_pep


def test_case_access(client, auth, golden):
    restricted = next(g for g in golden if g["pattern"] == "pep_unusual_activity")
    assert client.get(f"/cases/{restricted['case_id']}", headers=auth("USR-003")).status_code == 403
    assert client.get(f"/cases/{restricted['case_id']}", headers=auth("USR-004")).status_code == 200


def test_create_case_is_idempotent(client, auth, db):
    alert = db.scalars(
        select(Alert)
        .join(Customer, Customer.customer_id == Alert.customer_id)
        .where(Alert.status == "open", Customer.is_pep.is_(False))
    ).first()
    assert alert is not None
    h = auth("USR-003") | {"Idempotency-Key": uuid.uuid4().hex}
    r1 = client.post("/cases", json={"alert_ids": [alert.alert_id]}, headers=h)
    r2 = client.post("/cases", json={"alert_ids": [alert.alert_id]}, headers=h)
    assert r1.status_code == 201 and r2.status_code == 201
    assert r1.json()["case_id"] == r2.json()["case_id"]
    again = client.post(
        "/cases",
        json={"alert_ids": [alert.alert_id]},
        headers=auth("USR-003") | {"Idempotency-Key": uuid.uuid4().hex},
    )
    assert again.status_code == 409
    missing_key = client.post("/cases", json={"alert_ids": [alert.alert_id]}, headers=auth("USR-003"))
    assert missing_key.status_code == 422


def test_denials_are_audited(client, auth, db):
    acct = db.scalars(select(Account).join(Customer).where(Customer.region == "south")).first()
    before = len(db.scalars(select(AuditLog).where(AuditLog.outcome == "denied")).all())
    assert client.get(f"/accounts/{acct.account_id}/transactions", headers=auth("USR-001")).status_code == 403
    db.expire_all()
    after = len(db.scalars(select(AuditLog).where(AuditLog.outcome == "denied")).all())
    assert after == before + 1
