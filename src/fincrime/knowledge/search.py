"""Hybrid retrieval (checklist 5.5 to 5.7, decision D17).

    query ─┬─ BM25 over the chunks this user may read ──┐
           └─ Qdrant vector search with the ACL filter ─┴─ RRF fusion ─ rerank ─ top k

The ACL is applied *before* scoring on both sides (pre-filter), so a chunk the user may not read is
never scored, fused, reranked or shown to an agent. Superseded document versions are excluded unless
asked for. Every result carries its citation `DOC-xxxxx#section` and the index version.
"""

from __future__ import annotations

import logging
from pathlib import Path
from typing import Any, Literal

from sqlalchemy.orm import Session

from fincrime.auth.tokens import Principal
from fincrime.config import get_settings
from fincrime.db.models import Document
from fincrime.knowledge import acl
from fincrime.knowledge.chunking import Chunk
from fincrime.knowledge.index import KnowledgeIndex, build_index
from fincrime.knowledge.rerank import Candidate, rerank

log = logging.getLogger(__name__)
Mode = Literal["bm25", "vector", "hybrid", "hybrid_rerank"]


def allowed(doc: Document, p: Principal) -> bool:
    return acl.can_read(doc.allowed_roles or [], doc.allowed_groups or [], p)


def _matches(
    c: Chunk, p: Principal, doc_types: list[str] | None, related: str | None, superseded: bool
) -> bool:
    pl = c.payload
    return (
        acl.can_read_payload(pl, p)
        and (not doc_types or pl["doc_type"] in doc_types)
        and (related is None or related in pl["related_customer_ids"])
        and (superseded or pl["status"] == "current")
    )


def rrf(rankings: list[list[int]], k: int) -> dict[int, float]:
    """Reciprocal Rank Fusion: sum of 1 / (k + rank) over the rankings an item appears in."""
    scores: dict[int, float] = {}
    for ranking in rankings:
        for rank, i in enumerate(ranking, start=1):
            scores[i] = scores.get(i, 0.0) + 1.0 / (k + rank)
    return scores


def retrieve(
    idx: KnowledgeIndex,
    p: Principal,
    query: str,
    doc_types: list[str] | None = None,
    k: int = 5,
    mode: Mode = "hybrid_rerank",
    related_customer_id: str | None = None,
    include_superseded: bool = False,
    reranker: str | None = None,
) -> list[dict[str, Any]]:
    s = get_settings()
    allowed_ids = [
        i
        for i, c in enumerate(idx.chunks)
        if _matches(c, p, doc_types, related_customer_id, include_superseded)
    ]
    if not query.strip():  # listing, e.g. all adverse media about one customer
        return [_result(idx, Candidate(idx.chunks[i], 0.0), "none") for i in allowed_ids[:k]]

    bm: list[int] = []
    vec: list[int] = []
    if mode != "vector":
        bm = [i for i, _ in idx.bm25.top(query, allowed_ids, s.rag_candidates)]
    if mode != "bm25":
        flt = acl.qdrant_filter(p, doc_types, related_customer_id, include_superseded)
        vec = [i for i, _ in idx.vector_search(query, flt, s.rag_candidates)]
        ok = set(allowed_ids)
        leaked = [i for i in vec if i not in ok]
        if leaked:  # defence in depth: the two ACL implementations must agree
            log.error("ACL mismatch: vector search returned %d unreadable chunks", len(leaked))
            vec = [i for i in vec if i in ok]
    fused = rrf([r for r in (bm, vec) if r], s.rag_rrf_k)
    cands = [
        Candidate(
            idx.chunks[i],
            score,
            bm25_rank=bm.index(i) + 1 if i in bm else None,
            vector_rank=vec.index(i) + 1 if i in vec else None,
        )
        for i, score in sorted(fused.items(), key=lambda x: -x[1])
    ]
    method = "none"
    if mode == "hybrid_rerank":
        cands, method = rerank(query, cands[: s.rag_candidates], reranker)
    return [_result(idx, c, method) for c in cands[:k]]


def _result(idx: KnowledgeIndex, c: Candidate, method: str) -> dict[str, Any]:
    pl = c.chunk.payload
    return {
        "citation": c.chunk.chunk_id,
        "title": c.chunk.title,
        "section": c.chunk.section,
        "doc_type": pl["doc_type"],
        "version": pl["version"],
        "effective_date": pl["effective_date"],
        "score": round(c.rerank_score if c.rerank_score is not None else c.rrf, 4),
        "retrieval": {"bm25_rank": c.bm25_rank, "vector_rank": c.vector_rank, "reranker": method},
        "index_version": idx.version,
        "text": c.chunk.text[:1200],
    }


def search(
    db: Session,
    p: Principal,
    data_dir: Path,
    query: str,
    doc_types: list[str],
    k: int = 4,
    related_customer_id: str | None = None,
    mode: Mode = "hybrid_rerank",
) -> list[dict[str, Any]]:
    """Entry point used by the agent tools and the API."""
    idx = build_index(db, data_dir)
    return retrieve(idx, p, query, doc_types, k, mode, related_customer_id)


def chunk_exists(db: Session, data_dir: Path, chunk_id: str) -> bool:
    return build_index(db, data_dir).get(chunk_id) is not None
