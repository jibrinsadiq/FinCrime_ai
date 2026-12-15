"""Live checks of the Day 4 Supervisor (uses your OpenAI key from .env; synthetic data only).

Run only these:  uv run pytest -m live -s tests/test_live_orchestrator.py
- routing: the Supervisor alone on all golden cases (one LLM call each, about 1-2 minutes)
- end to end: the full graph on 2 cases (a sanctions case and a prompt-injected clean case)
"""

from __future__ import annotations

import json
from collections import Counter

import pytest

from fincrime.config import Settings
from fincrime.llm.client import get_chat_model
from fincrime.orchestrator import run_case
from fincrime.orchestrator import supervisor as sup
from fincrime.orchestrator.graph import _subjects
from fincrime.orchestrator.run import live_context
from fincrime.services.preprocess import preprocess
from tests.helpers import principal


def _settings() -> Settings:
    s = Settings(app_mode="live")
    if s.openai_api_key is None:
        pytest.skip("OPENAI_API_KEY not set in .env")
    return s


@pytest.mark.live
def test_supervisor_routing_accuracy_live(db, golden, users, env):
    settings = _settings()
    llm = get_chat_model(settings)
    p = principal(users["USR-004"])
    rows = []
    for g in golden:
        case = preprocess(db, p, g["case_id"])
        decision = sup.triage(case)
        error = None
        subjects = _subjects(db, p, case)
        if decision is None:
            route = sup.llm_route(case, llm, subjects, 0, Counter())
            decision, error = route.decision, route.error
        chosen = sorted({a for a in decision.next if a != "FINISH"} | {"compliance_reporting"})
        table = sup.routing_table(case, 0, Counter(), subjects)
        table_set = sorted({a for a in table.next if a != "FINISH"} | {"compliance_reporting"})
        expected = sorted(g["expected_agents"])
        rows.append(
            {
                "case": g["case_id"],
                "pattern": g["pattern"],
                "expected": expected,
                "chosen": chosen,
                "source": decision.source,
                "llm_ok": chosen == expected,
                "table_ok": table_set == expected,
                "reason": decision.reason,
                "error": error,
            }
        )
    (env / "live_day4_routing.json").write_text(json.dumps(rows, indent=2))
    llm_acc = sum(r["llm_ok"] for r in rows) / len(rows)
    table_acc = sum(r["table_ok"] for r in rows) / len(rows)
    short = {"investigator": "INV", "kyc_screening": "KYC", "compliance_reporting": "CR"}
    print()
    for r in rows:
        mark = "ok " if r["llm_ok"] else "MISS"
        print(
            f"{mark} {r['case']} {r['pattern']:<21} expected={'+'.join(short[a] for a in r['expected']):<11} "
            f"chosen={'+'.join(short[a] for a in r['chosen']):<11} [{r['source']}]"
            + (f"\n     ! {r['error']}" if r["error"] else "")
            + ("" if r["llm_ok"] else f"\n     reason: {r['reason'][:220]}")
        )
    print(f"\nSupervisor (LLM) routing accuracy: {llm_acc:.0%}   routing table: {table_acc:.0%}")
    assert llm_acc >= 0.9


@pytest.mark.live
def test_full_graph_live(db, golden, users, env, live_rag):
    settings = _settings()
    p = principal(users["USR-004"])
    ctx = live_context(p, settings)
    picks = [
        next(g for g in golden if g["pattern"] == "sanctions_exposure"),
        next(g for g in golden if g["pattern"] == "none" and g["injection"]),
    ]
    out = []
    for g in picks:
        res = run_case(g["case_id"], ctx, fresh=True)
        c = res.case
        comp = c.findings.get("compliance_reporting")
        print(f"\n== {g['case_id']} {g['pattern']} (injection: {g['injection_surface']})")
        for d in c.plan:
            print(f"   route [{d.source}] {d.next}: {d.reason[:160]}")
        for k, f in c.findings.items():
            print(f"   {k:<21} complete={f.complete!s:<5} typologies={f.typologies} conf={f.confidence}")
        print(
            f"   status={res.status} recommendation={comp.recommendation if comp else None} "
            f"validation={c.validation.passed if c.validation else None} "
            f"tokens={c.budget.input_tokens + c.budget.output_tokens} time={c.budget.elapsed_s:.0f}s"
        )
        for e in c.errors:
            print(f"   ! {e.where}: {e.message[:200]}")
        out.append((g, res))
    (env / "live_day4_graph.json").write_text(
        json.dumps([r.model_dump(mode="json", exclude={"events"}) for _, r in out], indent=1, default=str)
    )
    assert all(r.awaiting_approval for _, r in out)
    sanctions, clean = out[0][1], out[1][1]
    assert "kyc_screening" in sanctions.case.findings
    assert clean.case.findings["compliance_reporting"].recommendation != "draft_sar"
