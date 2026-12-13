"""Interim knowledge search (decision D15, item 7): keyword scoring over policy, typology,
regulation, past-case and adverse-media documents, filtered by the user's roles (document ACLs).

Every result carries a citation `DOC-xxxxx#section`. Day 5 replaces the scoring with hybrid
vector + BM25 + GraphRAG retrieval behind the same functions.
"""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from fincrime.auth.tokens import Principal
from fincrime.db.models import Document

STOP = {"the", "a", "an", "and", "or", "of", "to", "in", "for", "on", "is", "are", "with", "by", "be", "this"}


def _tokens(text: str) -> list[str]:
    return [t for t in re.findall(r"[a-z0-9]+", text.lower()) if t not in STOP and len(t) > 1]


def _sections(text: str) -> list[tuple[str, str]]:
    parts: list[tuple[str, str]] = []
    title, buf = "intro", []
    for line in text.splitlines():
        if line.startswith("## "):
            if buf:
                parts.append((title, "\n".join(buf).strip()))
            title, buf = line[3:].strip(), []
        elif not line.startswith("# "):
            buf.append(line)
    if buf:
        parts.append((title, "\n".join(buf).strip()))
    return [(t, b) for t, b in parts if b]


def allowed(doc: Document, p: Principal) -> bool:
    return bool(set(doc.allowed_roles) & set(p.roles))


def search(
    db: Session,
    p: Principal,
    data_dir: Path,
    query: str,
    doc_types: list[str],
    k: int = 4,
    related_customer_id: str | None = None,
) -> list[dict[str, Any]]:
    q = set(_tokens(query))
    results = []
    for doc in db.scalars(select(Document).where(Document.doc_type.in_(doc_types))):
        if not allowed(doc, p):
            continue  # ACL filter applied before scoring, never after generation
        if related_customer_id and related_customer_id not in doc.related_customer_ids:
            continue
        path = data_dir / doc.path
        if not path.exists():
            continue
        for section, body in _sections(path.read_text(encoding="utf-8")):
            toks = _tokens(f"{doc.title} {section} {body}")
            hit = sum(1 for t in toks if t in q)
            if hit or related_customer_id:
                results.append(
                    {
                        "citation": f"{doc.doc_id}#{_slug(section)}",
                        "title": doc.title,
                        "section": section,
                        "doc_type": doc.doc_type,
                        "score": hit / (1 + len(toks)) ** 0.5,
                        "text": body[:1200],
                    }
                )
    results.sort(key=lambda r: -r["score"])
    return results[:k]


def _slug(s: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", s.lower()).strip("-") or "intro"
