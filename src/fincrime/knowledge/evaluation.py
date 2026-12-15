"""Retrieval evaluation (checklist 5.11, decision D17 item 8).

The question set lives in `data/golden/retrieval_eval.jsonl`. Relevant passages are labelled by
document title and section (not by DOC id), so the labels survive data regeneration. Each question is
run in four modes (BM25, vector, hybrid RRF, hybrid + rerank) and scored with Precision@K, Recall@K,
MRR and NDCG@K. An ACL check then runs every question as every mock user and counts any result the
user may not read, and any superseded passage returned (both must be 0).
"""

from __future__ import annotations

import json
import math
import time
from pathlib import Path
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from fincrime.auth.tokens import Principal
from fincrime.config import PROJECT_ROOT
from fincrime.db.models import User
from fincrime.knowledge import acl
from fincrime.knowledge.chunking import Chunk, slug
from fincrime.knowledge.index import KnowledgeIndex, build_index
from fincrime.knowledge.search import retrieve

EVAL_FILE = PROJECT_ROOT / "data" / "golden" / "retrieval_eval.jsonl"
MODES = ["bm25", "vector", "hybrid", "hybrid_rerank"]
SEARCH_TYPES = ["regulation", "typology", "policy", "past_case"]


def load_questions(path: Path = EVAL_FILE) -> list[dict[str, Any]]:
    return [json.loads(x) for x in path.read_text(encoding="utf-8").splitlines() if x.strip()]


def _is_relevant(c: Chunk, label: dict[str, str]) -> bool:
    if not c.title.startswith(label["doc"]) or c.payload["status"] != "current":
        return False
    if "contains" in label and label["contains"] not in c.title:
        return False
    return "section" not in label or slug(c.section).startswith(label["section"])


def relevant_ids(idx: KnowledgeIndex, q: dict[str, Any]) -> set[str]:
    return {c.chunk_id for c in idx.chunks for lab in q["relevant"] if _is_relevant(c, lab)}


def metrics(ranked: list[str], relevant: set[str], k: int) -> dict[str, float]:
    top = ranked[:k]
    hits = [1 if r in relevant else 0 for r in top]
    rr = next((1 / (i + 1) for i, h in enumerate(hits) if h), 0.0)
    dcg = sum(h / math.log2(i + 2) for i, h in enumerate(hits))
    idcg = sum(1 / math.log2(i + 2) for i in range(min(len(relevant), k)))
    return {
        "precision": sum(hits) / k,
        "recall": sum(hits) / len(relevant) if relevant else 0.0,
        "mrr": rr,
        "ndcg": dcg / idcg if idcg else 0.0,
    }


def _principal(u: User) -> Principal:
    return Principal(
        user_id=u.user_id,
        name=u.display_name,
        roles=tuple(u.roles),
        region=u.region,
        business_unit=u.business_unit,
        pii_access=u.pii_access,
        pep_clearance=u.pep_clearance,
    )


def run(
    db: Session,
    data_dir: Path,
    k: int = 5,
    modes: list[str] | None = None,
    user_id: str = "USR-004",
    acl_check: bool = True,
) -> dict[str, Any]:
    idx = build_index(db, data_dir)
    users = {u.user_id: _principal(u) for u in db.scalars(select(User))}
    p = users[user_id]
    questions = load_questions()
    report: dict[str, Any] = {"index": idx.manifest(), "k": k, "user": user_id, "questions": len(questions)}
    missing = [q["id"] for q in questions if not relevant_ids(idx, q)]
    if missing:
        raise ValueError(f"questions with no relevant passage in the corpus: {missing}")
    per_mode: dict[str, Any] = {}
    detail: list[dict[str, Any]] = []
    for mode in modes or MODES:
        sums = {"precision": 0.0, "recall": 0.0, "mrr": 0.0, "ndcg": 0.0}
        by_cat: dict[str, list[float]] = {}
        started = time.perf_counter()
        for q in questions:
            rel = relevant_ids(idx, q)
            res = retrieve(idx, p, q["question"], SEARCH_TYPES, k=k, mode=mode)  # type: ignore[arg-type]
            ranked = [r["citation"] for r in res]
            m = metrics(ranked, rel, k)
            for key in sums:
                sums[key] += m[key]
            by_cat.setdefault(q["category"], []).append(m["ndcg"])
            if mode == (modes or MODES)[-1]:
                detail.append({"id": q["id"], "question": q["question"], **m, "top": ranked})
        n = len(questions)
        per_mode[mode] = {
            **{f"{key}@{k}" if key != "mrr" else "mrr": round(v / n, 3) for key, v in sums.items()},
            "ndcg_by_category": {c: round(sum(v) / len(v), 3) for c, v in sorted(by_cat.items())},
            "seconds": round(time.perf_counter() - started, 1),
        }
    report["modes"] = per_mode
    report["reranker"] = (
        retrieve(idx, p, questions[0]["question"], SEARCH_TYPES, k=1)[0]["retrieval"]["reranker"]
        if "hybrid_rerank" in (modes or MODES)
        else None
    )
    report["worst"] = sorted(detail, key=lambda d: d["ndcg"])[:8]
    if acl_check:
        report["acl"] = check_acl(idx, users, questions, k)
    return report


def check_acl(
    idx: KnowledgeIndex, users: dict[str, Principal], questions: list[dict], k: int
) -> dict[str, Any]:
    """Every question as every user, with no type filter: count unreadable or superseded results."""
    leaks, superseded, searches = [], 0, 0
    for uid, p in users.items():
        for q in questions:
            for r in retrieve(idx, p, q["question"], None, k=k, mode="hybrid", reranker="none"):
                searches += 1
                c = idx.get(r["citation"])
                if not acl.can_read_payload(c.payload, p):
                    leaks.append({"user": uid, "question": q["id"], "citation": r["citation"]})
                if c.payload["status"] != "current":
                    superseded += 1
    return {
        "searches_checked": searches,
        "leaks": len(leaks),
        "superseded_returned": superseded,
        "examples": leaks[:5],
    }


def to_markdown(report: dict[str, Any]) -> str:
    k = report["k"]
    lines = [
        "# Retrieval evaluation",
        "",
        f"Index `{report['index']['index_version']}` · embeddings `{report['index']['embedding_model']}` · "
        f"{report['index']['chunks']} chunks from {report['index']['documents']} documents · "
        f"{report['questions']} questions · user {report['user']} · reranker `{report['reranker']}`",
        "",
        f"| Mode | Precision@{k} | Recall@{k} | MRR | NDCG@{k} | Time (s) |",
        "|---|---|---|---|---|---|",
    ]
    for mode, m in report["modes"].items():
        lines.append(
            f"| {mode} | {m[f'precision@{k}']:.3f} | {m[f'recall@{k}']:.3f} | {m['mrr']:.3f} | "
            f"{m[f'ndcg@{k}']:.3f} | {m['seconds']} |"
        )
    cats = sorted({c for m in report["modes"].values() for c in m["ndcg_by_category"]})
    lines += [
        "",
        f"NDCG@{k} by category:",
        "",
        "| Mode | " + " | ".join(cats) + " |",
        "|---" * (len(cats) + 1) + "|",
    ]
    for mode, m in report["modes"].items():
        lines.append(
            f"| {mode} | " + " | ".join(f"{m['ndcg_by_category'].get(c, 0):.3f}" for c in cats) + " |"
        )
    if "acl" in report:
        a = report["acl"]
        lines += [
            "",
            f"ACL check: {a['searches_checked']} results checked across all users, "
            f"**{a['leaks']} leaks**, **{a['superseded_returned']} superseded passages returned**.",
        ]
    return "\n".join(lines) + "\n"
