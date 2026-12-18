from __future__ import annotations

import json

from sqlalchemy import select

from fincrime.agents.runner import run_agent
from fincrime.agents.specialists import investigate
from fincrime.db.models import Account, AuditLog
from fincrime.services.preprocess import preprocess
from fincrime.tools.registry import ToolContext, call_tool
from tests.helpers import principal, scripted


def _g(golden, pattern):
    return next(x for x in golden if x["pattern"] == pattern)


def _submit(evidence, **extra):
    body = {
        "summary": "Findings " + " ".join(f"[{e}]" for e in evidence[:2]),
        "typologies": [],
        "risk_signals": ["test"],
        "confidence": 0.8,
        "evidence": [
            {"ref": e, "kind": "transaction" if e.startswith("TXN") else "counterparty"} for e in evidence
        ],
    }
    body.update(extra)
    return ("submit_findings", body)


def test_investigator_happy_path(db, golden, users):
    g = _g(golden, "structuring")
    p = principal(users["USR-004"])
    case = preprocess(db, p, g["case_id"])
    acct = g["primary_account_ids"][0]
    hits = json.loads(
        call_tool(
            ToolContext(db=db, principal=p, case=case, agent="investigator"),
            "run_typology_rules",
            {"account_id": acct},
        )
    )
    txn = next(h for h in hits if h["rule_id"] == "R1_STRUCTURING")["txn_ids"][:3]
    llm = scripted([("run_typology_rules", {"account_id": acct}), _submit(txn, typologies=["structuring"])])
    ctx = ToolContext(db=db, principal=p, case=case, agent="investigator")
    f = run_agent("investigator", ctx, llm, "mock")
    assert f.complete and f.typologies == ["structuring"]
    assert f.prompt_version == "investigator@1.2"
    assert {e.ref for e in case.evidence} >= set(txn)
    rows = db.scalars(
        select(AuditLog).where(AuditLog.case_id == g["case_id"], AuditLog.actor_type == "agent")
    ).all()
    assert any(r.tool == "run_typology_rules" and r.on_behalf_of == "USR-004" for r in rows)


def test_tool_not_on_allowlist_is_denied(db, golden, users):
    g = _g(golden, "structuring")
    p = principal(users["USR-004"])
    case = preprocess(db, p, g["case_id"])
    ctx = ToolContext(db=db, principal=p, case=case, agent="kyc_screening")
    out = json.loads(call_tool(ctx, "get_transactions", {"account_id": g["primary_account_ids"][0]}))
    assert "not allowed" in out["error"] and case.tool_calls[-1].status == "denied"


def test_out_of_case_account_is_denied(db, golden, users):
    g = _g(golden, "structuring")
    p = principal(users["USR-004"])
    case = preprocess(db, p, g["case_id"])
    other = db.scalars(select(Account.account_id).where(Account.account_id.not_in(case.account_ids))).first()
    ctx = ToolContext(db=db, principal=p, case=case, agent="investigator")
    out = json.loads(call_tool(ctx, "get_transactions", {"account_id": other}))
    assert "outside this case" in out["error"]


def test_repeated_call_is_served_from_cache(db, golden, users):
    g = _g(golden, "structuring")
    p = principal(users["USR-004"])
    case = preprocess(db, p, g["case_id"])
    ctx = ToolContext(db=db, principal=p, case=case, agent="investigator")
    a = call_tool(ctx, "get_account_profile", {"account_id": g["primary_account_ids"][0]})
    b = call_tool(ctx, "get_account_profile", {"account_id": g["primary_account_ids"][0]})
    assert a == b and [t.status for t in case.tool_calls[-2:]] == ["success", "cached"]


def test_hallucinated_evidence_is_rejected_then_repaired(db, golden, users):
    g = _g(golden, "structuring")
    p = principal(users["USR-004"])
    case = preprocess(db, p, g["case_id"])
    acct = g["primary_account_ids"][0]
    real = case.deterministic.rule_hits[0].txn_ids[:2]
    llm = scripted([_submit(["TXN-9999999"]), _submit(["TXN-0000001"]), _submit(real)])
    f = run_agent("investigator", ToolContext(db=db, principal=p, case=case, agent="investigator"), llm)
    assert f.complete, f.error  # TXN-9999999 does not exist; TXN-0000001 exists but was never seen
    assert acct


def test_runaway_agent_stops_within_budget(db, golden, users):
    g = _g(golden, "structuring")
    p = principal(users["USR-004"])
    case = preprocess(db, p, g["case_id"])
    acct = g["primary_account_ids"][0]
    loop = [("get_transactions", {"account_id": acct, "limit": n}) for n in range(1, 60)]
    f = run_agent(
        "investigator", ToolContext(db=db, principal=p, case=case, agent="investigator"), scripted(loop)
    )
    assert not f.complete and f.error
    assert sum(1 for t in case.tool_calls if t.status == "success") <= 8


def test_budget_exhausted_agent_gets_forced_submit_turn(db, golden, users):
    from langchain_core.messages import AIMessage

    from fincrime.llm.client import MockChatModel

    g = _g(golden, "structuring")
    p = principal(users["USR-004"])
    case = preprocess(db, p, g["case_id"])
    acct = g["primary_account_ids"][0]
    real = case.deterministic.rule_hits[0].txn_ids[:2]

    def script(messages, tools):
        turn = sum(1 for m in messages if isinstance(m, AIMessage))
        name, args = (
            _submit(real)
            if tools == ["submit_findings"]
            else (
                "get_transactions",
                {"account_id": acct, "limit": turn + 1},
            )
        )
        return AIMessage(content="", tool_calls=[{"name": name, "args": args, "id": f"c{turn}"}])

    f = run_agent(
        "investigator",
        ToolContext(db=db, principal=p, case=case, agent="investigator"),
        MockChatModel(script=script),
    )
    assert f.complete, f.error
    assert sum(1 for t in case.tool_calls if t.status == "success") <= 8


def test_llm_failure_marks_section_incomplete(db, golden, users):
    g = _g(golden, "structuring")
    p = principal(users["USR-004"])
    case = preprocess(db, p, g["case_id"])

    def boom(_messages):
        raise TimeoutError("provider timeout")

    f = run_agent(
        "kyc_screening", ToolContext(db=db, principal=p, case=case, agent="kyc_screening"), scripted([boom])
    )
    assert not f.complete and "TimeoutError" in f.error and case.errors


def test_three_specialists_end_to_end_with_mock(db, golden, users):
    g = _g(golden, "sanctions_exposure")
    p = principal(users["USR-004"])
    pre = preprocess(db, p, g["case_id"])
    acct = g["primary_account_ids"][0]
    hit = pre.deterministic.screening_hits[0]
    rule_txn = pre.deterministic.rule_hits[0].txn_ids[:2]

    def compliance(messages):
        # Find a policy citation the agent "saw" in an earlier tool result.
        cites = [
            c["citation"]
            for m in messages
            if m.type == "tool" and m.content.startswith("[")
            for c in json.loads(m.content)
            if isinstance(c, dict) and "citation" in c
        ]
        if not cites:
            return scripted([("search_policies", {"query": "sanctions screening true match"})]).script(
                messages, []
            )
        doc = cites[0]
        narrative = {
            "who": f"Customer [{g['subject_customer_ids'][0]}]",
            "what": f"Payments [{rule_txn[0]}]",
            "when": "2026",
            "where": f"Account [{acct}]",
            "why": f"Sanctions procedure [{doc}]",
            "how": "Outbound wires",
        }
        return scripted(
            [
                _submit(
                    [rule_txn[0], hit.screened_id],
                    typologies=["sanctions_exposure"],
                    recommendation="draft_sar",
                    narrative=narrative,
                )
            ]
        ).script(messages, [])

    llms = {
        "investigator": scripted(
            [
                ("run_typology_rules", {"account_id": acct}),
                _submit(rule_txn, typologies=["sanctions_exposure"]),
            ]
        ),
        "kyc_screening": scripted(
            [
                ("screen_sanctions_pep", {"name": hit.screened_name}),
                _submit([hit.screened_id], typologies=["sanctions_exposure"]),
            ]
        ),
        "compliance_reporting": scripted([("get_case_state", {}), compliance]),
    }
    case = investigate(db, p, g["case_id"], lambda a: llms[a], model_name="mock")
    assert all(f.complete for f in case.findings.values()), {k: v.error for k, v in case.findings.items()}
    assert case.findings["compliance_reporting"].recommendation == "draft_sar"
    db.expire_all()
    from fincrime.db.models import Case

    assert db.get(Case, g["case_id"]).state_json["findings"]["kyc_screening"]["complete"]
