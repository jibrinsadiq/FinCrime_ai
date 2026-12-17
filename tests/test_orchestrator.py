"""Day 4: Supervisor orchestration with the mock LLM (no API key, no cost)."""

from __future__ import annotations

import json
import re
from collections import Counter

import pytest
from langchain_core.messages import AIMessage, HumanMessage

from fincrime.audit.log import verify_chain
from fincrime.config import get_settings
from fincrime.db.models import Case, DeadLetter
from fincrime.llm.client import MockChatModel
from fincrime.orchestrator import OrchestratorContext, run_case
from fincrime.orchestrator import supervisor as sup
from fincrime.orchestrator.graph import _subjects
from fincrime.services.preprocess import preprocess
from tests.helpers import principal, scripted


def _g(golden, pattern):
    return next(x for x in golden if x["pattern"] == pattern)


def _round(messages) -> int:
    first = next(m for m in messages if isinstance(m, HumanMessage))
    return int(re.search(r"\(round (\d+)\)", first.content).group(1))


def supervisor_llm(plan: list[dict], calls: Counter | None = None) -> MockChatModel:
    """Supervisor answers plan[round-1] (clamped to the last entry)."""

    def script(messages, _tools):
        if calls is not None:
            calls["supervisor"] += 1
        args = plan[min(_round(messages), len(plan)) - 1]
        return AIMessage(content="", tool_calls=[{"name": "route_to_agent", "args": args, "id": "r1"}])

    return MockChatModel(script=script)


def _submit(refs, **extra):
    body = {
        "summary": "Findings " + " ".join(f"[{r}]" for r in refs[:2]),
        "typologies": [],
        "risk_signals": ["test"],
        "confidence": 0.8,
        "evidence": [{"ref": r, "kind": "transaction" if r.startswith("TXN") else "customer"} for r in refs],
    }
    body.update(extra)
    return ("submit_findings", body)


def specialist_llms(case, g, typology, recommendation="draft_sar", calls: Counter | None = None):
    acct = g["primary_account_ids"][0]
    cus = g["subject_customer_ids"][0]
    rule_txn = case.deterministic.rule_hits[0].txn_ids[:2]

    def compliance(messages):
        cites = [
            c["citation"]
            for m in messages
            if m.type == "tool" and m.content.startswith("[")
            for c in json.loads(m.content)
            if isinstance(c, dict) and "citation" in c
        ]
        if not cites:
            return scripted([("search_policies", {"query": "suspicious activity reporting"})]).script(
                messages, []
            )
        narrative = {
            "who": f"Customer [{cus}]",
            "what": f"Payments [{rule_txn[0]}]",
            "when": "2026",
            "where": f"Account [{acct}]",
            "why": f"Policy [{cites[0]}]",
            "how": "Wires",
        }
        return scripted(
            [
                _submit(
                    [rule_txn[0], cus],
                    typologies=[typology],
                    recommendation=recommendation,
                    narrative=narrative,
                )
            ]
        ).script(messages, [])

    def counted(name, model):
        inner = model.script

        def script(messages, tools):
            if calls is not None and sum(isinstance(m, AIMessage) for m in messages) == 0:
                calls[name] += 1
            return inner(messages, tools)

        return MockChatModel(script=script)

    return {
        "investigator": counted(
            "investigator",
            scripted(
                [("run_typology_rules", {"account_id": acct}), _submit(rule_txn, typologies=[typology])]
            ),
        ),
        "kyc_screening": counted(
            "kyc_screening",
            scripted([("get_customer_kyc", {"customer_id": cus}), _submit([cus], typologies=[typology])]),
        ),
        "compliance_reporting": counted(
            "compliance_reporting", scripted([("get_case_state", {}), compliance])
        ),
    }


def _ctx(users, llms, user="USR-004", fallback=None):
    return OrchestratorContext(
        principal=principal(users[user]),
        llm_for=lambda a: llms[a],
        fallback_for=(lambda a: fallback.get(a)) if fallback else None,
        model_name="mock",
        fallback_name="mock-fallback",
    )


BOTH = {"next": ["investigator", "kyc_screening"], "reason": "screening hit and money movement"}
FINISH = {"next": ["FINISH"], "reason": "enough evidence"}


# ----------------------------------------------------------------------------- routing
def test_routing_table_accuracy_on_golden_set(db, golden, users):
    p = principal(users["USR-004"])
    hits = []
    for g in golden:
        case = preprocess(db, p, g["case_id"])
        d = sup.triage(case) or sup.routing_table(case, 0, Counter(), _subjects(db, p, case))
        chosen = {a for a in d.next if a != "FINISH"} | {"compliance_reporting"}
        hits.append(chosen == set(g["expected_agents"]))
    accuracy = sum(hits) / len(hits)
    print(f"\nrouting table accuracy: {sum(hits)}/{len(hits)} = {accuracy:.0%}")
    assert accuracy == 1.0


def test_triage_skips_specialists_when_no_signals(db, golden, users):
    case = preprocess(db, principal(users["USR-004"]), golden[0]["case_id"])
    quiet = case.model_copy(deep=True)
    quiet.deterministic.rule_hits, quiet.deterministic.screening_hits, quiet.deterministic.graph = [], [], []
    quiet.risk.tier = "low"
    assert sup.triage(quiet).next == ["FINISH"]
    assert sup.triage(case) is None


def test_supervisor_output_is_validated():
    runs = Counter()
    bad = sup.RouteToAgent(next=["FINISH", "investigator"], reason="x")
    assert sup.check(bad, runs)
    assert sup.check(sup.RouteToAgent(next=["investigator"], reason="x"), Counter(investigator=2))
    assert not sup.check(sup.RouteToAgent(**BOTH), runs)


# ----------------------------------------------------------------------------- full graph
def test_parallel_specialists_then_approval(db, golden, users):
    g = _g(golden, "sanctions_exposure")
    pre = preprocess(db, principal(users["USR-004"]), g["case_id"])
    llms = specialist_llms(pre, g, "sanctions_exposure")
    llms["supervisor"] = supervisor_llm([BOTH, FINISH])
    res = run_case(g["case_id"], _ctx(users, llms), fresh=True)

    assert res.awaiting_approval and res.status == "awaiting_approval", res.events
    case = res.case
    assert all(f.complete for f in case.findings.values()), {k: f.error for k, f in case.findings.items()}
    assert [d.source for d in case.plan] == ["llm", "llm"]
    assert case.plan[0].next == ["investigator", "kyc_screening"] and case.plan[1].next == ["FINISH"]
    nodes = [e["node"] for e in res.events]
    # Both specialists ran in the same step, between the two supervisor decisions.
    i = nodes.index("supervisor")
    assert set(nodes[i + 1 : i + 3]) == {"investigator", "kyc_screening"} and nodes[i + 3] == "supervisor"
    assert case.validation.passed
    db.expire_all()
    assert db.get(Case, g["case_id"]).status == "awaiting_approval"
    assert verify_chain(db)[0]  # parallel agents did not fork the audit hash chain

    # The human decision resumes the paused graph; a SAR draft needs a second approver (Day 7 four-eyes).
    maker = run_case(
        g["case_id"], _ctx(users, llms, "USR-003"), "decide", decision={"decision": "approve", "reason": "ok"}
    )
    assert maker.status == "awaiting_mlro" and maker.pause["stage"] == "mlro"
    done = run_case(
        g["case_id"], _ctx(users, llms), "decide", decision={"decision": "approve", "reason": "agree"}
    )
    assert done.status == "sar_drafted" and not done.awaiting_approval
    db.expire_all()
    assert db.get(Case, g["case_id"]).status == "sar_drafted"


def test_invalid_supervisor_output_falls_back_to_routing_table(db, golden, users):
    g = _g(golden, "mule_network")
    pre = preprocess(db, principal(users["USR-004"]), g["case_id"])
    llms = specialist_llms(pre, g, "mule_network", "escalate_l2")
    llms["supervisor"] = supervisor_llm([{"next": ["FINISH", "investigator"], "reason": "confused"}])
    res = run_case(g["case_id"], _ctx(users, llms), fresh=True)
    case = res.case
    assert case.plan[0].source == "fallback_table"
    assert case.plan[0].next == ["investigator", "kyc_screening"]  # mule rule hit -> KYC too
    assert any("invalid supervisor output" in e.message for e in case.errors)
    assert res.awaiting_approval


def test_supervisor_provider_failure_uses_fallback_model(db, golden, users):
    g = _g(golden, "structuring")
    pre = preprocess(db, principal(users["USR-004"]), g["case_id"])
    llms = specialist_llms(pre, g, "structuring", "escalate_l2")

    def down(_m, _t):
        raise TimeoutError("primary down")

    llms["supervisor"] = MockChatModel(script=down)
    fb = {"supervisor": supervisor_llm([{"next": ["investigator"], "reason": "rules"}, FINISH])}
    res = run_case(g["case_id"], _ctx(users, llms, fallback=fb), fresh=True)
    case = res.case
    assert case.plan[0].source == "llm" and case.plan[0].next == ["investigator"]
    assert any("switched to mock-fallback" in e.message for e in case.errors)
    assert "kyc_screening" not in case.findings


def test_specialist_provider_failure_uses_fallback_model(db, golden, users):
    g = _g(golden, "structuring")
    pre = preprocess(db, principal(users["USR-004"]), g["case_id"])
    good = specialist_llms(pre, g, "structuring", "escalate_l2")

    def down(_m, _t):
        raise TimeoutError("primary down")

    llms = dict(good, investigator=MockChatModel(script=down))
    llms["supervisor"] = supervisor_llm([{"next": ["investigator"], "reason": "rules"}, FINISH])
    res = run_case(
        g["case_id"], _ctx(users, llms, fallback={"investigator": good["investigator"]}), fresh=True
    )
    f = res.case.findings["investigator"]
    assert f.complete and "fallback" in f.model


def test_follow_up_round_and_round_limit(db, golden, users):
    g = _g(golden, "round_tripping")
    pre = preprocess(db, principal(users["USR-004"]), g["case_id"])
    llms = specialist_llms(pre, g, "round_tripping", "escalate_l2")
    again = {
        "next": ["investigator"],
        "reason": "check the second hop",
        "investigator_request": "Trace the funds returning to the subject.",
    }
    calls = Counter()
    llms["supervisor"] = supervisor_llm([again, again, again], calls)
    res = run_case(g["case_id"], _ctx(users, llms), fresh=True)
    plan = res.case.plan
    # round 1 + one follow-up, then the round guard finishes the case without asking the LLM.
    assert [d.source for d in plan] == ["llm", "llm", "guard"]
    assert calls["supervisor"] == 2
    inv_calls = [t for t in res.case.tool_calls if t.agent == "investigator"]
    assert [t.status for t in inv_calls] == ["success", "cached"]  # follow-up reused the cached result
    assert res.awaiting_approval


def test_token_budget_guard_stops_early(db, golden, users, monkeypatch):
    g = _g(golden, "structuring")
    pre = preprocess(db, principal(users["USR-004"]), g["case_id"])
    llms = specialist_llms(pre, g, "structuring", "escalate_l2")
    llms["supervisor"] = supervisor_llm([BOTH])
    monkeypatch.setattr(get_settings(), "case_token_budget", 0)
    res = run_case(g["case_id"], _ctx(users, llms), fresh=True)
    assert res.case.plan[0].source == "guard"
    assert set(res.case.findings) == {"compliance_reporting"}
    assert any("stopped early" in w for w in res.case.validation.warnings)


def test_crash_then_resume_from_checkpoint(db, golden, users):
    g = _g(golden, "pep_unusual_activity")
    pre = preprocess(db, principal(users["USR-004"]), g["case_id"])
    calls = Counter()
    llms = specialist_llms(pre, g, "pep_unusual_activity", "escalate_l2", calls)
    llms["supervisor"] = supervisor_llm([BOTH, FINISH], calls)
    crash = {"armed": True}

    def llm_for(agent):
        if agent == "investigator" and crash["armed"]:
            crash["armed"] = False
            raise RuntimeError("simulated crash: process killed")
        return llms[agent]

    ctx = OrchestratorContext(principal=principal(users["USR-004"]), llm_for=llm_for, model_name="mock")
    res = run_case(g["case_id"], ctx, fresh=True)
    assert res.status == "failed" and "investigator" in res.next
    db.expire_all()
    dl = db.query(DeadLetter).filter_by(case_id=g["case_id"]).all()
    assert dl[-1].resumable and dl[-1].status == "open"
    assert calls["supervisor"] == 1 and calls["investigator"] == 0

    resumed = run_case(g["case_id"], ctx, "resume")
    assert resumed.awaiting_approval, resumed.events
    # Finished steps were not repeated: supervisor round 1 and KYC ran once in total
    # (if KYC finished before the crash, its result was kept from the checkpoint).
    assert calls["kyc_screening"] == 1 and calls["investigator"] == 1 and calls["supervisor"] == 2
    db.expire_all()
    assert db.query(DeadLetter).filter_by(case_id=g["case_id"]).all()[-1].status == "resolved"


def test_report_failure_goes_to_dead_letter_after_one_repair(db, golden, users):
    g = _g(golden, "high_risk_geography")
    pre = preprocess(db, principal(users["USR-004"]), g["case_id"])
    llms = specialist_llms(pre, g, "high_risk_geography", "escalate_l2")

    def down(_m, _t):
        raise TimeoutError("down")

    llms["compliance_reporting"] = MockChatModel(script=down)
    llms["supervisor"] = supervisor_llm([{"next": ["investigator"], "reason": "geo"}, FINISH])
    res = run_case(g["case_id"], _ctx(users, llms), fresh=True)
    assert res.status == "failed" and not res.awaiting_approval
    assert [d.source for d in res.case.plan][-1] == "validator"
    db.expire_all()
    row = db.query(DeadLetter).filter_by(case_id=g["case_id"]).all()[-1]
    assert not row.resumable and row.stage == "validate"


def test_validator_flags_closing_a_high_risk_case(db, golden, users):
    g = _g(golden, "layering_shell")
    pre = preprocess(db, principal(users["USR-004"]), g["case_id"])
    assert pre.risk.tier == "high"
    llms = specialist_llms(pre, g, "layering_shell", "close_false_positive")
    llms["supervisor"] = supervisor_llm([BOTH, FINISH])
    res = run_case(g["case_id"], _ctx(users, llms), fresh=True)
    # One repair pass, still closing: goes to the human with the issue flagged.
    assert res.awaiting_approval and not res.case.validation.passed
    assert "risk score is high" in res.case.validation.issues[0]
    assert sum(1 for d in res.case.plan if d.source == "validator") == 1


def test_auditor_cannot_run_cases(golden, users):
    from fincrime.auth.policy import PermissionDenied

    with pytest.raises(PermissionDenied):
        run_case(golden[0]["case_id"], _ctx(users, {}, user="USR-005"))


# ----------------------------------------------------------------------------- API
@pytest.fixture
def api_llms(client, golden, users, db):
    from fincrime.api.main import app, get_orchestrator_context

    g = _g(golden, "pass_through")
    pre = preprocess(db, principal(users["USR-004"]), g["case_id"])
    llms = specialist_llms(pre, g, "pass_through", "escalate_l2")
    llms["supervisor"] = supervisor_llm([{"next": ["investigator"], "reason": "pass-through rule"}, FINISH])

    def override(p):
        return OrchestratorContext(principal=p, llm_for=lambda a: llms[a], model_name="mock")

    app.dependency_overrides[get_orchestrator_context] = lambda: override
    yield g
    app.dependency_overrides.clear()


def test_run_endpoint_sync_and_stream(client, auth, api_llms):
    cid = api_llms["case_id"]
    r = client.post(f"/cases/{cid}/run?fresh=true", headers=auth("USR-004"))
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["status"] == "awaiting_approval" and body["awaiting_approval"]
    assert body["recommendation"] == "escalate_l2" and body["routing"][0]["next"] == ["investigator"]

    r = client.get(f"/cases/{cid}/run", headers=auth("USR-004"))
    assert r.status_code == 200 and r.json()["status"] == "awaiting_approval"

    with client.stream("POST", f"/cases/{cid}/run?fresh=true&stream=true", headers=auth("USR-004")) as s:
        assert s.headers["content-type"].startswith("text/event-stream")
        events = [json.loads(line[6:]) for line in s.iter_lines() if line.startswith("data: ")]
    nodes = [e["node"] for e in events]
    assert nodes[0] == "preprocess" and "supervisor" in nodes and nodes[-1] == "end"
    assert events[-1]["awaiting_approval"]


def test_run_endpoint_denies_auditor(client, auth, golden):
    r = client.post(f"/cases/{golden[0]['case_id']}/run", headers=auth("USR-005"))
    assert r.status_code == 403
