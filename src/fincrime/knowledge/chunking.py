"""Structure-aware chunking (checklist 5.3).

Documents are Markdown. Each `## ` section becomes a chunk; text before the first heading is the
`intro` chunk. A section longer than `max_words` is split on paragraph boundaries with a one-paragraph
overlap. Chunk ids are citations: `DOC-xxxxx#section-slug` (plus `-p2`, `-p3` for split sections).
The embedded text starts with the document title and section heading, so a chunk keeps its context.
"""

from __future__ import annotations

import hashlib
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

MAX_WORDS = 450  # about 600 tokens


def slug(s: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", s.lower()).strip("-") or "intro"


@dataclass
class Chunk:
    chunk_id: str  # also the citation
    doc_id: str
    title: str
    section: str
    text: str
    payload: dict[str, Any] = field(default_factory=dict)

    @property
    def embed_text(self) -> str:
        return f"{self.title}\n{self.section}\n{self.text}"

    @property
    def digest(self) -> str:
        return hashlib.sha256(self.embed_text.encode()).hexdigest()


def sections(markdown: str) -> list[tuple[str, str]]:
    parts: list[tuple[str, str]] = []
    title, buf = "intro", []
    for line in markdown.splitlines():
        if line.startswith("## "):
            if "\n".join(buf).strip():
                parts.append((title, "\n".join(buf).strip()))
            title, buf = line[3:].strip(), []
        elif not line.startswith("# "):
            buf.append(line)
    if "\n".join(buf).strip():
        parts.append((title, "\n".join(buf).strip()))
    return parts


def _split(body: str, max_words: int) -> list[str]:
    if len(body.split()) <= max_words:
        return [body]
    paras = [p for p in re.split(r"\n\s*\n", body) if p.strip()]
    out, cur = [], []
    for para in paras:
        if cur and len(" ".join(cur).split()) + len(para.split()) > max_words:
            out.append("\n\n".join(cur))
            cur = [cur[-1]]  # one-paragraph overlap keeps the thread between parts
        cur.append(para)
    out.append("\n\n".join(cur))
    return out


def chunk_document(doc_id: str, title: str, markdown: str, max_words: int = MAX_WORDS) -> list[Chunk]:
    chunks: list[Chunk] = []
    seen: set[str] = set()
    for section, body in sections(markdown):
        base = slug(section)
        while base in seen:
            base += "-x"
        seen.add(base)
        for i, part in enumerate(_split(body, max_words), start=1):
            cid = f"{doc_id}#{base}" if i == 1 else f"{doc_id}#{base}-p{i}"
            chunks.append(Chunk(cid, doc_id, title, section, part))
    return chunks


def chunk_file(doc_id: str, title: str, path: Path) -> list[Chunk]:
    if not path.exists():
        return []
    return chunk_document(doc_id, title, path.read_text(encoding="utf-8"))
