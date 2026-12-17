"""Day 7: human approval API, role checks per recommendation, four-eyes rule, idempotency, more_info."""

from __future__ import annotations

import uuid

import pytest

from fincrime.audit.log import verify_chain
from fincrime.auth.policy import PermissionDenied
from fincrime.db.models import AuditLog, Case
from fincrime.orchestrator import OrchestratorContext, run_case
from fincrime.orchestrator.approval import DecisionError, check_decision, required_permission
from fincrime.services.preprocess import preprocess
from tests.helpers import principal
from tests.test_orchestrator import FINISH, _ctx, specialist_llms, supervisor_llm


def _case_for(db, golden, users, user_id: str, pattern: str | None = None) -> dict:
    """A golden case the given user may see (region, business unit, not restricted)."""
    for g in golden:
        row = db.get(Case, g["case_id"])
        if pattern and g["pattern"] != pattern:
            continue
        u = users[user_id]
        if (
            u["region"] in ("all", row.region)
            and u["business_unit"] in ("all", row.business_unit)
            and row.classification != "restricted"
            and g["pattern"] != "none"
        ):
            return g
    raise AssertionError(f"no visible case for {user_id}")


def _start(db, users, g, recommendation, user="USR-004"):
    pre = preprocess(db, principal(users["USR-004"]), g["case_id"])
    llms = specialist_llms(pre, g, (g["expected_typologies"] or ["structuring"])[0], recommendation)
    llms["supervisor"] = supervisor_llm([{"next": ["investigator"], "reason": "rules"}, FINISH])
    res = run_case(g["case_id"], _ctx(users, llms, user), fresh=True)
    assert res.awaiting_approval and res.pause["stage"] == "review", res.events
    return llms, res


def _decide(users, llms, g, user, decision, reason="checked"):
    return run_case(
        g["case_id"], _ctx(users, llms, user), "decide", decision={"decision": decision, "reason": reason}
    )


# ----------------------------------------------------------------------------- rules (unit)
def test_permission_table():
    review = {"stage": "review", "recommendation": "draft_sar", "risk_tier": "medium"}
    assert required_permission(review, "approve") == "cases:decide"
    assert required_permission(review, "reject") == "cases:decide_routine"
    assert (
        required_permission({**review, "recommendation": "escalate_l2"}, "approve") == "cases:decide_routine"
    )
    close = {**review, "recommendation": "close_false_positive"}
    assert required_permission(close, "approve") == "cases:decide_routine"
    assert required_permission({**close, "risk_tier": "high"}, "approve") == "cases:decide"
    assert required_permission({"stage": "mlro"}, "reject") == "sar:approve"


def test_reasons_and_more_info_limit(users):
    p = principal(users["USR-004"])
    pause = {"stage": "review", "recommendation": "close_false_positive", "risk_tier": "low"}
    with pytest.raises(DecisionError, match="reason"):
        check_decision(p, pause, {"decision": "approve", "reason": ""})
    with pytest.raises(DecisionError, match="reason"):
        check_decision(p, pause, {"decision": "reject"})
    with pytest.raises(DecisionError, match="already requested"):
        check_decision(p, {**pause, "more_info_used": 1}, {"decision": "more_info", "reason": "why?"})
    check_decision(p, pause, {"decision": "approve", "reason": "salary explained"})


# ----------------------------------------------------------------------------- graph
def test_l1_can_escalate_but_cannot_make_a_sar(db, golden, users):
    g = _case_for(db, golden, users, "USR-001")
    llms, _ = _start(db, users, g, "draft_sar", user="USR-001")
    with pytest.raises(PermissionDenied, match="cases:decide"):
        _decide(users, llms, g, "USR-001", "approve")
    _decide(users, llms, g, "USR-001", "reject", "needs a second look")  # reject is routine
    db.expire_all()
    assert db.get(Case, g["case_id"]).status == "in_analysis"

    llms, _ = _start(db, users, g, "escalate_l2", user="USR-001")
    done = _decide(users, llms, g, "USR-001", "approve")
    assert done.status == "escalated"


def test_four_eyes_on_sar_drafts(db, golden, users):
    g = _case_for(db, golden, users, "USR-004", "structuring")
    llms, _ = _start(db, users, g, "draft_sar")
    maker = _decide(users, llms, g, "USR-004", "approve", "SAR justified")
    assert maker.status == "awaiting_mlro" and maker.awaiting_approval
    assert maker.pause["stage"] == "mlro" and maker.pause["maker"] == "USR-004"
    db.expire_all()
    assert db.get(Case, g["case_id"]).status == "awaiting_mlro"

    with pytest.raises(PermissionDenied, match="four-eyes"):
        _decide(users, llms, g, "USR-004", "approve")  # the maker cannot also be the checker
    with pytest.raises(PermissionDenied, match="sar:approve"):
        _decide(users, llms, g, "USR-003", "approve")  # L2 is not an MLRO
    done = _decide(users, llms, g, "USR-007", "approve", "four-eyes check done")
    assert done.status == "sar_drafted" and not done.awaiting_approval
    assert [(a.user_id, a.stage) for a in done.case.approvals] == [("USR-004", "review"), ("USR-007", "mlro")]
    db.expire_all()
    actions = [r.action for r in db.query(AuditLog).filter_by(case_id=g["case_id"])]
    assert "sar_maker_approval" in actions and actions[-1] == "case_decision"
    assert verify_chain(db)[0]


def test_more_info_reruns_specialists_once(db, golden, users):
    g = _case_for(db, golden, users, "USR-004", "pass_through")
    llms, first = _start(db, users, g, "escalate_l2")
    again = _decide(users, llms, g, "USR-003", "more_info", "Where did the inbound funds come from?")
    assert again.awaiting_approval and again.pause["more_info_used"] == 1
    reviewer = [d for d in again.case.plan if d.source == "reviewer"]
    assert reviewer and reviewer[0].next == ["investigator"]
    assert len(again.case.tool_calls) > len(first.case.tool_calls)  # the investigator worked again
    with pytest.raises(DecisionError, match="already requested"):
        _decide(users, llms, g, "USR-003", "more_info", "and again?")
    assert _decide(users, llms, g, "USR-003", "approve").status == "escalated"


def test_restricted_case_needs_pep_clearance_to_decide(db, golden, users):
    restricted = next(g for g in golden if db.get(Case, g["case_id"]).classification == "restricted")
    with pytest.raises(PermissionDenied):
        run_case(
            restricted["case_id"],
            OrchestratorContext(principal=principal(users["USR-003"]), llm_for=lambda a: None),
            "decide",
            decision={"decision": "approve", "reason": "x"},
        )


# ----------------------------------------------------------------------------- API
@pytest.fixture
def decision_api(client, golden, users, db):
    from fincrime.api.main import app, get_orchestrator_context

    g = _case_for(db, golden, users, "USR-004", "mule_network")
    pre = preprocess(db, principal(users["USR-004"]), g["case_id"])
    llms = specialist_llms(pre, g, "mule_network", "draft_sar")
    llms["supervisor"] = supervisor_llm([{"next": ["investigator"], "reason": "mule"}, FINISH])

    def override(p):
        return OrchestratorContext(principal=p, llm_for=lambda a: llms[a], model_name="mock")

    app.dependency_overrides[get_orchestrator_context] = lambda: override
    yield g
    app.dependency_overrides.clear()


def test_decision_endpoint(client, auth, decision_api):
    cid = decision_api["case_id"]
    url = f"/cases/{cid}/decision"
    assert client.post(f"/cases/{cid}/run?fresh=true", headers=auth("USR-004")).status_code == 200

    body = {"decision": "approve", "reason": "pattern confirmed"}
    # The idempotency key is required.
    assert client.post(url, json=body, headers=auth("USR-003")).status_code == 422
    # The auditor may read cases but not decide.
    key = str(uuid.uuid4())
    r = client.post(url, json=body, headers={**auth("USR-005"), "Idempotency-Key": key})
    assert r.status_code == 403

    key = str(uuid.uuid4())
    h = {**auth("USR-003"), "Idempotency-Key": key}
    r = client.post(url, json=body, headers=h)
    assert r.status_code == 200, r.text
    first = r.json()
    assert first["status"] == "awaiting_mlro" and first["pause"]["stage"] == "mlro"
    # Retry with the same key and body: same answer, nothing decided twice.
    r2 = client.post(url, json=body, headers=h)
    assert r2.status_code == 200 and r2.headers.get("Idempotent-Replay") == "1"
    assert r2.json()["approvals"] == first["approvals"]
    # Same key, different body: refused.
    assert client.post(url, json={**body, "reason": "other"}, headers=h).status_code == 409

    # Four-eyes: L2 cannot check, the MLRO can.
    r = client.post(url, json=body, headers={**auth("USR-003"), "Idempotency-Key": str(uuid.uuid4())})
    assert r.status_code == 403 and "sar:approve" in r.json()["detail"]
    r = client.post(url, json=body, headers={**auth("USR-004"), "Idempotency-Key": str(uuid.uuid4())})
    assert r.status_code == 200 and r.json()["status"] == "sar_drafted"
    # Nothing left to decide.
    r = client.post(url, json=body, headers={**auth("USR-004"), "Idempotency-Key": str(uuid.uuid4())})
    assert r.status_code == 409
