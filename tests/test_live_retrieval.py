"""Live retrieval evaluation (Day 5): OpenAI embeddings + LLM reranker on the 66-question eval set.

Run only this:  uv run pytest -m live -s tests/test_live_retrieval.py   (about 2-4 minutes)
Same as `uv run fincrime eval-retrieval` with APP_MODE=live, inside the test dataset.
"""

from __future__ import annotations

import json

import pytest

from fincrime.config import get_settings
from fincrime.knowledge import evaluation


@pytest.mark.live
def test_retrieval_eval_live(db, env, live_rag):
    report = evaluation.run(db, get_settings().active_data_dir())
    (env / "live_day5_retrieval.json").write_text(json.dumps(report, indent=2))
    print("\n" + evaluation.to_markdown(report))
    for w in report["worst"][:5]:
        print(f"  weakest {w['id']} ndcg={w['ndcg']:.2f}: {w['question']}\n      top: {w['top'][:3]}")
    assert report["acl"]["leaks"] == 0 and report["acl"]["superseded_returned"] == 0
    assert report["reranker"] == "llm"
    assert report["modes"]["hybrid_rerank"]["ndcg@5"] >= 0.75
