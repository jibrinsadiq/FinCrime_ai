"""Day 5: hybrid RAG (chunking, ACL pre-filter, hybrid search, reranker, citations, GraphRAG, eval)."""

from __future__ import annotations

import json

import pytest
from sqlalchemy import select

from fincrime.config import get_settings
from fincrime.db.models import Customer, Document
from fincrime.knowledge import acl, evaluation
from fincrime.knowledge.chunking import chunk_document
from fincrime.knowledge.graphrag import graph_context, link_entities
from fincrime.knowledge.index import build_index
from fincrime.knowledge.rerank import rerank
from fincrime.knowledge.search import retrieve, rrf
from tests.helpers import principal


@pytest.fixture
def idx(db):
    return build_index(db, get_settings().active_data_dir())


def test_chunking_follows_headings_and_splits_long_sections():
    long = "\n\n".join(f"Paragraph {i} " + "word " * 120 for i in range(6))
    md = f"# Title\n\nIntro text.\n\n## 2. Thresholds\nShort.\n\n## Long part\n{long}"
    chunks = chunk_document("DOC-00001", "Title", md, max_words=300)
    ids = [c.chunk_id for c in chunks]
    assert ids[:2] == ["DOC-00001#intro", "DOC-00001#2-thresholds"]
    assert ids[2] == "DOC-00001#long-part" and ids[3] == "DOC-00001#long-part-p2"
    assert all(len(c.text.split()) <= 380 for c in chunks)
    assert chunks[1].embed_text.startswith("Title\n2. Thresholds")


def test_index_has_corpus_and_reuses_unchanged_collection(db, idx):
    types = {c.payload["doc_type"] for c in idx.chunks}
    assert {"regulation", "typology", "policy", "past_case", "adverse_media"} <= types
    recs = [c for c in idx.chunks if c.section.startswith("Recommendation ")]
    assert len({c.section.split(":")[0] for c in recs}) == 40  # all 40 FATF Recommendations
    assert build_index(db, get_settings().active_data_dir()).version == idx.version


def test_qdrant_filter_and_python_acl_agree_for_every_user(idx, users):
    for u in users.values():
        p = principal(u)
        expected = {c.chunk_id for c in idx.chunks if acl.can_read_payload(c.payload, p)}
        pts, _ = idx.client.scroll(
            idx.collection,
            scroll_filter=acl.qdrant_filter(p, include_superseded=True),
            limit=1000,
            with_payload=["chunk_id"],
        )
        assert {pt.payload["chunk_id"] for pt in pts} == expected, u["user_id"]


def test_acl_roles_pep_and_region(db, idx, users):
    l1, l2, mlro, admin = (principal(users[x]) for x in ("USR-001", "USR-003", "USR-004", "USR-006"))
    q = "past case outcome lessons"
    assert retrieve(idx, l1, q, ["past_case"]) == []  # senior roles only
    pep_case = next(
        c for c in idx.chunks if c.payload["doc_type"] == "past_case" and "Politically" in c.title
    )
    seen_l2 = {r["citation"] for r in retrieve(idx, l2, "politically exposed persons", ["past_case"], k=20)}
    seen_mlro = {
        r["citation"] for r in retrieve(idx, mlro, "politically exposed persons", ["past_case"], k=20)
    }
    assert pep_case.chunk_id not in seen_l2 and pep_case.chunk_id in seen_mlro  # PEP clearance
    assert retrieve(idx, admin, "cash reporting threshold", ["policy"]) == []  # admin: no internal policy
    assert retrieve(idx, admin, "cash reporting threshold", ["regulation"])  # public FATF paraphrase is fine
    # adverse media follows the subject's region / business unit
    for c in idx.chunks:
        if c.payload["doc_type"] != "adverse_media":
            continue
        cust = db.get(Customer, c.payload["related_customer_ids"][0])
        visible = cust.region == l1.region and cust.business_unit == l1.business_unit and not cust.is_pep
        assert acl.can_read_payload(c.payload, l1) == visible


def test_superseded_policy_is_excluded_unless_asked(idx, users):
    p = principal(users["USR-004"])
    q = "cash reporting threshold 15,000 USD"
    assert all("superseded" not in r["title"] for r in retrieve(idx, p, q, ["policy"], k=10))
    old = retrieve(idx, p, q, ["policy"], k=10, include_superseded=True)
    assert any("superseded" in r["title"] for r in old)


def test_rrf_fuses_rankings():
    s = rrf([[1, 2, 3], [3, 1]], k=60)
    assert s[1] > s[3] > s[2]
    assert s[1] == pytest.approx(1 / 61 + 1 / 62)


@pytest.mark.parametrize("mode", ["bm25", "vector", "hybrid", "hybrid_rerank"])
def test_search_modes_return_cited_results(idx, users, mode):
    res = retrieve(
        idx, principal(users["USR-001"]), "tipping-off: telling the customer about a report", k=3, mode=mode
    )
    assert res and all(r["citation"].startswith("DOC-") and "#" in r["citation"] for r in res)
    assert all(r["index_version"] == idx.version for r in res)
    if mode in ("bm25", "hybrid", "hybrid_rerank"):
        assert any("tipping" in r["citation"] for r in res)


def test_llm_reranker_falls_back_to_lexical(idx, users):
    from fincrime.knowledge.search import Candidate

    cands = [Candidate(c, 0.01) for c in idx.chunks[:5]]
    out, method = rerank("structuring", cands, method="llm")  # mock mode has no real model
    assert method == "lexical_fallback" and len(out) == 5


def test_validator_checks_section_citations(db, users, idx):
    from fincrime.agents.schemas import _exists

    p = principal(users["USR-001"])
    real = next(c.chunk_id for c in idx.chunks if c.payload["doc_type"] == "policy")
    assert _exists(db, p, real)
    assert not _exists(db, p, real.split("#")[0] + "#no-such-section")
    past = next(c.chunk_id for c in idx.chunks if c.payload["doc_type"] == "past_case")
    assert not _exists(db, p, past)  # exists, but L1 may not read it


def test_graph_rag_links_entities_and_returns_cited_facts(db, golden, users):
    g = next(x for x in golden if x["pattern"] == "sanctions_exposure")
    cid = g["subject_customer_ids"][0]
    p = principal(users["USR-004"])
    out = graph_context(db, p, get_settings().active_data_dir(), cid, "payments to a sanctioned party")
    assert out["graph_facts"] and all("fact" in f and "cites" in f for f in out["graph_facts"])
    assert any("sanctions" in f["fact"] for f in out["graph_facts"])
    assert out["knowledge"] and out["knowledge"][0]["citation"].startswith("DOC-")
    name = db.get(Customer, cid).full_name
    assert cid in link_entities(f"what do we know about {name.upper()}?", {cid: name})


def test_graph_rag_adds_document_nodes(db, users):
    doc = db.scalars(select(Document).where(Document.doc_type == "adverse_media")).first()
    cid = doc.related_customer_ids[0]
    out = graph_context(db, principal(users["USR-004"]), get_settings().active_data_dir(), cid, "")
    assert out["graph"]["documents"] >= 1
    assert any(f["cites"] and f["cites"][0].startswith(doc.doc_id) for f in out["graph_facts"])


def test_graph_rag_tool_is_allowlisted_and_scoped(db, golden, users):
    from fincrime.services.preprocess import preprocess
    from fincrime.tools.registry import ALLOWLISTS, ToolContext, call_tool

    assert "graph_rag_search" in ALLOWLISTS["investigator"]
    assert "graph_rag_search" not in ALLOWLISTS["kyc_screening"]
    g = next(x for x in golden if x["pattern"] == "mule_network")
    p = principal(users["USR-004"])
    case = preprocess(db, p, g["case_id"])
    ctx = ToolContext(db=db, principal=p, case=case, agent="investigator")
    cid = g["subject_customer_ids"][0]
    res = json.loads(
        call_tool(ctx, "graph_rag_search", {"customer_id": cid, "query": "money mule collector"})
    )
    assert res["graph_facts"]
    denied = json.loads(call_tool(ctx, "graph_rag_search", {"customer_id": "CUS-999999", "query": "x"}))
    assert "not permitted" in denied["error"]


def test_retrieval_eval_set_and_metrics(db):
    qs = evaluation.load_questions()
    assert len(qs) >= 50 and len({q["id"] for q in qs}) == len(qs)
    m = evaluation.metrics(["a", "b", "c"], {"b"}, k=3)
    assert m["mrr"] == 0.5 and m["recall"] == 1.0 and m["precision"] == pytest.approx(1 / 3)
    report = evaluation.run(db, get_settings().active_data_dir(), modes=["bm25", "hybrid_rerank"])
    assert report["acl"]["leaks"] == 0 and report["acl"]["superseded_returned"] == 0
    assert report["modes"]["bm25"]["ndcg@5"] > 0.7
    assert report["modes"]["hybrid_rerank"]["mrr"] > 0.7


def test_llm_reranker_orders_by_model_scores(idx, monkeypatch):
    from langchain_core.messages import AIMessage

    from fincrime.knowledge import rerank as rr
    from fincrime.llm import client
    from fincrime.llm.client import MockChatModel

    def script(messages, tools):
        assert tools == ["RerankScores"]
        scores = [{"i": 0, "relevance": 0}, {"i": 1, "relevance": 1}, {"i": 2, "relevance": 3}]
        return AIMessage(
            content="", tool_calls=[{"name": "RerankScores", "args": {"scores": scores}, "id": "c1"}]
        )

    monkeypatch.setattr(client, "get_chat_model", lambda *a, **k: MockChatModel(script=script))
    cands = [rr.Candidate(c, 0.016) for c in idx.chunks[:3]]
    out, method = rr.rerank("q", cands, method="llm")
    assert method == "llm" and out[0].chunk is idx.chunks[2] and out[-1].chunk is idx.chunks[0]


def test_knowledge_search_endpoint_applies_acl(client, auth):
    r = client.get(
        "/knowledge/search", params={"q": "past case outcome", "types": "past_case"}, headers=auth("USR-001")
    )
    assert r.status_code == 200 and r.json() == []
    r = client.get(
        "/knowledge/search", params={"q": "past case outcome", "types": "past_case"}, headers=auth("USR-004")
    )
    assert r.status_code == 200 and r.json()[0]["citation"].startswith("DOC-")
    assert client.get("/knowledge/search", params={"q": "x y"}).status_code in (401, 403)
