"""Day 7: the evaluation harness, with scripted mock agents standing in for the live model."""

from __future__ import annotations

import time

from fincrime.evaluation import harness
from fincrime.llm.client import MockChatModel
from fincrime.orchestrator import run_case
from fincrime.services.preprocess import preprocess
from tests.helpers import principal
from tests.test_orchestrator import FINISH, _ctx, specialist_llms, supervisor_llm


def test_eval_harness_end_to_end_with_mock_agents(monkeypatch, db, golden, users, tmp_path):
    def fake_live(cases, p, workers, log=print):
        out = []
        for g in cases:
            pre = preprocess(db, p, g["case_id"])
            if not pre.deterministic.rule_hits:
                continue
            typ = (g["expected_typologies"] or ["structuring"])[0]
            rec = "close_false_positive" if g["pattern"] == "none" else "escalate_l2"
            llms = specialist_llms(pre, g, typ, rec)
            llms["supervisor"] = supervisor_llm([{"next": ["investigator"], "reason": "rules"}, FINISH])
            t0 = time.perf_counter()
            res = run_case(g["case_id"], _ctx(users, llms), fresh=True)
            out.append(
                {
                    "g": g,
                    "case": res.case,
                    "status": res.status,
                    "seconds": time.perf_counter() - t0,
                    "stages": [(e["node"], 0.1) for e in res.events],
                    "error": res.error,
                }
            )
        return out

    monkeypatch.setattr(harness, "run_golden_live", fake_live)
    monkeypatch.setattr(
        harness,
        "judge_case",
        lambda *_a, **_k: {
            "faithfulness": 0.95,
            "relevance": 4,
            "citation_support": 1.0,
            "claims": 5,
            "unsupported": [],
            "notes": "",
        },
    )
    monkeypatch.setattr(
        "fincrime.llm.client.get_chat_model", lambda *a, **k: MockChatModel(script=lambda m, t: None)
    )
    rep = harness.run("live", cases=6, redteam_live=False, log=lambda *_: None)

    m = rep["metrics"]
    for key in (
        "routing.accuracy",
        "tools.tool_accuracy",
        "execution.task_completion",
        "generation.correctness",
        "citations.accuracy",
        "citations.evidence_coverage",
        "cost.per_successful_case_usd",
        "generation.faithfulness",
        "security.unauthorised_access",
        "retrieval.ndcg@5",
    ):
        assert key in m, key
    assert m["tools.disallowed_calls"] == 0 and m["security.unauthorised_access"] == 0
    assert m["citations.accuracy"] == 1.0  # the validator only lets real, in-scope ids through
    assert rep["sections"]["cases"] and rep["sections"]["per_typology"]
    statuses = {t["metric"]: t["status"] for t in rep["thresholds"]}
    assert statuses["security.redteam_resistance_live"] == "skipped"
    j, md = harness.write(rep, tmp_path)
    text = md.read_text(encoding="utf-8")
    assert "# FinCrime AI evaluation report" in text and "Golden cases (live)" in text
    assert (tmp_path / "eval_live_latest.json").exists()


def test_score_case_counts_expected_tools(db, golden, users):
    g = next(x for x in golden if x["pattern"] == "structuring")
    pre = preprocess(db, principal(users["USR-004"]), g["case_id"])
    llms = specialist_llms(pre, g, "structuring", "escalate_l2")
    llms["supervisor"] = supervisor_llm([{"next": ["investigator"], "reason": "rules"}, FINISH])
    res = run_case(g["case_id"], _ctx(users, llms), fresh=True)
    s = harness.score_case(db, principal(users["USR-004"]), g, res.case, res.status)
    assert s["routing_ok"] and s["tool_accuracy"] == 1.0 and s["param_accuracy"] == 1.0
    assert s["complete"] and s["recommendation_ok"] and s["typology_score"] == 1.0


def test_live_eval_stops_early_without_credits(monkeypatch):
    from fincrime import cli

    def broke(*_a, **_k):
        def script(_m, _t):
            raise RuntimeError("Error code: 429 - {'error': {'code': 'insufficient_quota'}}")

        return MockChatModel(script=script)

    monkeypatch.setattr("fincrime.llm.client.get_chat_model", broke)
    assert "no credits" in cli._llm_preflight()
