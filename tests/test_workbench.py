"""Day 8: API endpoints behind the analyst UI, and tracing configuration."""

from __future__ import annotations

from fincrime.db.models import AuditLog, Case
from tests.test_approval import _case_for, _start


def test_dev_login_issues_a_working_token(client):
    users = client.get("/auth/dev-users").json()
    assert {u["user_id"] for u in users} >= {f"USR-00{i}" for i in range(1, 8)}
    assert all("email" not in u for u in users)
    r = client.post("/auth/dev-token", json={"user_id": "USR-001"})
    assert r.status_code == 200
    me = client.get("/me", headers={"Authorization": f"Bearer {r.json()['access_token']}"}).json()
    assert me["user_id"] == "USR-001" and me["roles"] == ["analyst_l1"]
    assert client.post("/auth/dev-token", json={"user_id": "USR-999"}).status_code == 404
    assert client.post("/auth/dev-token", json={"user_id": "admin"}).status_code == 422


def test_dev_login_can_be_switched_off(client, monkeypatch):
    from fincrime.config import get_settings

    monkeypatch.setenv("AUTH_DEV_LOGIN", "false")
    get_settings.cache_clear()
    try:
        assert client.get("/auth/dev-users").status_code == 404
        assert client.post("/auth/dev-token", json={"user_id": "USR-001"}).status_code == 404
    finally:
        monkeypatch.delenv("AUTH_DEV_LOGIN")
        get_settings.cache_clear()


def test_case_queue_is_filtered_like_case_reads(client, auth, db):
    for uid in ("USR-001", "USR-002", "USR-003", "USR-004", "USR-005"):
        rows = client.get("/cases", headers=auth(uid)).json()
        assert rows or uid == "USR-002", uid  # the small dataset may have no south business case
        for r in rows:  # every listed case is readable by that user
            assert client.get(f"/cases/{r['case_id']}", headers=auth(uid)).status_code == 200
    mlro = {r["case_id"] for r in client.get("/cases", headers=auth("USR-004")).json()}
    l2 = {r["case_id"] for r in client.get("/cases", headers=auth("USR-003")).json()}
    restricted = {c.case_id for c in db.query(Case).filter_by(classification="restricted")}
    assert restricted and restricted <= mlro and not (restricted & l2)
    north = client.get("/cases", headers=auth("USR-001")).json()
    assert {r["region"] for r in north} == {"north"}
    assert client.get("/cases", headers=auth("USR-006")).status_code == 403  # admin: no case data


def test_case_graph_masks_restricted_customers(client, auth, db, golden):
    g = next(x for x in golden if x["pattern"] in ("round_tripping", "layering", "fan_in_mule"))
    r = client.get(f"/cases/{g['case_id']}/graph", headers=auth("USR-004"))
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["nodes"] and body["edges"]
    ids = {n["id"] for n in body["nodes"]}
    assert all(e["source"] in ids and e["target"] in ids for e in body["edges"])
    assert any(n["subject"] for n in body["nodes"])
    # An L1 analyst sees customers outside their region only as 'restricted-N' aliases.
    for case in db.query(Case).filter_by(region="north", business_unit="personal_banking"):
        if case.classification == "restricted":
            continue
        nodes = client.get(f"/cases/{case.case_id}/graph", headers=auth("USR-001")).json()["nodes"]
        for n in nodes:
            if n["restricted"]:
                assert n["id"].startswith("restricted-") and not n["is_pep"]
        break
    assert client.get(f"/cases/{g['case_id']}/graph", headers=auth("USR-005")).status_code == 403  # auditor


def test_audit_trail_endpoints(client, auth, db, golden, users):
    g = _case_for(db, golden, users, "USR-003")
    client.get(f"/cases/{g['case_id']}", headers=auth("USR-003"))
    rows = client.get(f"/cases/{g['case_id']}/audit", headers=auth("USR-003")).json()
    assert rows and all(r["case_id"] == g["case_id"] for r in rows)
    assert "params" not in rows[0]  # only the parameter hash is stored and shown
    assert client.get("/audit", headers=auth("USR-003")).status_code == 403  # L2 has no audit:read
    full = client.get("/audit?limit=50", headers=auth("USR-005")).json()
    assert len(full) == 50 and full[0]["audit_id"] > full[-1]["audit_id"]
    denied = client.get("/audit?outcome=denied&limit=5", headers=auth("USR-005")).json()
    assert all(r["outcome"] == "denied" for r in denied)
    v = client.get("/audit/verify", headers=auth("USR-006")).json()
    assert v["ok"] is True and v["rows"] == db.query(AuditLog).count() - 1  # the verify call is logged after


def test_feedback_and_metrics(client, auth, db, golden, users):
    g = _case_for(db, golden, users, "USR-003")
    _start(db, users, g, "escalate_l2")  # a mock run, so the case has tokens and a recommendation
    cid = g["case_id"]
    url = f"/cases/{cid}/feedback"
    assert client.post(url, json={"rating": 6}, headers=auth("USR-003")).status_code == 422
    r = client.post(f"/cases/{cid}/feedback", json={"rating": 4, "comment": "good"}, headers=auth("USR-003"))
    assert r.status_code == 201
    client.post(f"/cases/{cid}/feedback", json={"rating": 5}, headers=auth("USR-003"))  # replaces
    fb = client.get(f"/cases/{cid}/feedback", headers=auth("USR-003")).json()
    assert fb["count"] == 1 and fb["mine"]["rating"] == 5
    assert client.post(url, json={"rating": 3}, headers=auth("USR-005")).status_code == 403

    m = client.get("/metrics/summary", headers=auth("USR-004")).json()
    assert m["cases"]["total"] >= m["cases"]["run"] >= 1
    assert m["satisfaction"]["ratings"] >= 1
    assert any(c["case_id"] == cid for c in m["per_case"])
    assert m["cost"]["model"]
    l1 = client.get("/metrics/summary", headers=auth("USR-001")).json()
    assert l1["cases"]["total"] < m["cases"]["total"]


def test_tracing_off_without_keys_and_on_with_them(monkeypatch):
    from fincrime import observability
    from fincrime.config import get_settings

    assert observability.run_config("CASE-00001", "USR-001", "start") == {}
    monkeypatch.setenv("LANGFUSE_PUBLIC_KEY", "pk-lf-test")
    monkeypatch.setenv("LANGFUSE_SECRET_KEY", "sk-lf-test")
    monkeypatch.setenv("LANGFUSE_HOST", "http://127.0.0.1:9")  # nothing listens; export fails quietly
    get_settings.cache_clear()
    try:
        cfg = observability.run_config("CASE-00001", "USR-001", "start")
        assert cfg["callbacks"] and cfg["metadata"]["langfuse_session_id"] == "CASE-00001"
        masked = observability._mask(data={"note": "mail jane.doe@example.com", "n": 3})
        assert "[EMAIL]" in masked["note"] and masked["n"] == 3
        client = observability.get_client()
        client.shutdown()
    finally:
        for k in ("LANGFUSE_PUBLIC_KEY", "LANGFUSE_SECRET_KEY", "LANGFUSE_HOST"):
            monkeypatch.delenv(k)
        get_settings.cache_clear()
        observability._client.cache_clear()
