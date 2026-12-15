"""Knowledge index (checklist 5.2 and 5.4): chunks + embeddings in Qdrant, plus an in-memory BM25.

- Qdrant runs embedded on disk (`data/generated/<size>/qdrant/`) unless `QDRANT_URL` points at a
  server (for example the `qdrant` service in docker-compose.yml). Decision D17 item 1.
- Every point carries the ACL payload (`allowed_roles`, `regions`, `business_units`,
  `requires_pep_clearance`) plus `doc_type`, `status` and `related_customer_ids`, so permission
  filtering happens inside the vector query.
- The index version is a hash of the embedding model and every chunk's text and ACL. If the corpus
  changes the index is rebuilt; if not, the existing collection is reused (embeddings are cached too).
"""

from __future__ import annotations

import atexit
import hashlib
import json
import logging
import threading
import uuid
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from qdrant_client import QdrantClient
from qdrant_client import models as qm
from sqlalchemy import select
from sqlalchemy.orm import Session

from fincrime.config import Settings, get_settings
from fincrime.db.models import Document
from fincrime.knowledge.acl import acl_payload
from fincrime.knowledge.bm25 import BM25
from fincrime.knowledge.chunking import Chunk, chunk_file
from fincrime.knowledge.embeddings import Embedder, get_embedder

log = logging.getLogger(__name__)
KEYWORD_FIELDS = ["allowed_roles", "regions", "business_units", "doc_type", "status", "related_customer_ids"]

_lock = threading.RLock()
_clients: dict[str, QdrantClient] = {}
_indexes: dict[str, KnowledgeIndex] = {}


def load_chunks(db: Session, data_dir: Path) -> list[Chunk]:
    chunks: list[Chunk] = []
    for d in db.scalars(select(Document).order_by(Document.doc_id)):
        base = {
            "doc_id": d.doc_id,
            "doc_type": d.doc_type,
            "title": d.title,
            "source": d.source,
            "version": d.version,
            "status": d.status or "current",
            "effective_date": str(d.effective_date),
            "classification": d.classification,
            "jurisdiction": d.jurisdiction,
            "related_customer_ids": list(d.related_customer_ids or []),
            **acl_payload(d.allowed_roles or [], d.allowed_groups or []),
        }
        for c in chunk_file(d.doc_id, d.title, data_dir / d.path):
            c.payload = {**base, "chunk_id": c.chunk_id, "section": c.section}
            chunks.append(c)
    return chunks


def _version(embedder: Embedder, chunks: list[Chunk]) -> str:
    h = hashlib.sha256(embedder.name.encode())
    for c in chunks:
        h.update(c.digest.encode())
        h.update(json.dumps(c.payload, sort_keys=True).encode())
    return h.hexdigest()[:12]


def _client(settings: Settings, data_dir: Path) -> QdrantClient:
    key = settings.qdrant_url or str((data_dir / "qdrant").resolve())
    with _lock:
        if key not in _clients:
            if settings.qdrant_url:
                api_key = settings.qdrant_api_key.get_secret_value() if settings.qdrant_api_key else None
                _clients[key] = QdrantClient(url=settings.qdrant_url, api_key=api_key)
            else:
                _clients[key] = QdrantClient(path=key)
        return _clients[key]


def point_id(chunk_id: str) -> str:
    return str(uuid.uuid5(uuid.NAMESPACE_URL, f"fincrime:{chunk_id}"))


@dataclass
class KnowledgeIndex:
    chunks: list[Chunk]
    version: str
    embedder: Embedder
    client: QdrantClient
    collection: str
    bm25: BM25

    def __post_init__(self) -> None:
        self.pos = {c.chunk_id: i for i, c in enumerate(self.chunks)}

    def get(self, chunk_id: str) -> Chunk | None:
        i = self.pos.get(chunk_id)
        return None if i is None else self.chunks[i]

    def vector_search(self, query: str, flt: qm.Filter, k: int) -> list[tuple[int, float]]:
        vec = self.embedder.embed([query])[0]
        res = self.client.query_points(
            self.collection, query=vec, query_filter=flt, limit=k, with_payload=["chunk_id"]
        )
        return [
            (self.pos[p.payload["chunk_id"]], p.score)
            for p in res.points
            if p.payload["chunk_id"] in self.pos
        ]

    def scroll(self, flt: qm.Filter, limit: int = 50) -> list[int]:
        pts, _ = self.client.scroll(
            self.collection, scroll_filter=flt, limit=limit, with_payload=["chunk_id"]
        )
        return sorted(self.pos[p.payload["chunk_id"]] for p in pts if p.payload["chunk_id"] in self.pos)

    def manifest(self) -> dict[str, Any]:
        return {
            "index_version": self.version,
            "embedding_model": self.embedder.name,
            "collection": self.collection,
            "chunks": len(self.chunks),
            "documents": len({c.doc_id for c in self.chunks}),
        }


def build_index(
    db: Session, data_dir: Path, settings: Settings | None = None, force: bool = False
) -> KnowledgeIndex:
    """Load the index for this data folder, (re)building the Qdrant collection only when needed."""
    settings = settings or get_settings()
    data_dir = Path(data_dir)
    chunks = load_chunks(db, data_dir)
    embedder = get_embedder(settings, cache_dir=data_dir)
    version = _version(embedder, chunks)
    cache_key = f"{data_dir.resolve()}|{settings.qdrant_url}|{version}"
    with _lock:
        if not force and cache_key in _indexes:
            return _indexes[cache_key]
        client = _client(settings, data_dir)
        collection = f"{settings.qdrant_collection}_{data_dir.name}"
        manifest_path = data_dir / "kb_manifest.json"
        old = json.loads(manifest_path.read_text()) if manifest_path.exists() else {}
        fresh = (
            not force
            and old.get("index_version") == version
            and client.collection_exists(collection)
            and client.count(collection).count == len(chunks)
        )
        if not fresh:
            _rebuild(client, collection, embedder, chunks, server=bool(settings.qdrant_url))
        idx = KnowledgeIndex(
            chunks, version, embedder, client, collection, BM25([c.embed_text for c in chunks])
        )
        manifest_path.write_text(json.dumps(idx.manifest(), indent=2))
        if not fresh:
            log.info("knowledge index built: %s", idx.manifest())
        _indexes[cache_key] = idx
        return idx


def _rebuild(
    client: QdrantClient, collection: str, embedder: Embedder, chunks: list[Chunk], server: bool
) -> None:
    if client.collection_exists(collection):
        client.delete_collection(collection)
    client.create_collection(
        collection, vectors_config=qm.VectorParams(size=embedder.dims, distance=qm.Distance.COSINE)
    )
    if server:  # payload indexes speed up filtered search on a server; embedded mode has none
        for f in KEYWORD_FIELDS:
            client.create_payload_index(collection, f, qm.PayloadSchemaType.KEYWORD)
        client.create_payload_index(collection, "requires_pep_clearance", qm.PayloadSchemaType.BOOL)
    vectors = embedder.embed([c.embed_text for c in chunks])
    for i in range(0, len(chunks), 128):
        client.upsert(
            collection,
            points=[
                qm.PointStruct(id=point_id(c.chunk_id), vector=v, payload=c.payload)
                for c, v in zip(chunks[i : i + 128], vectors[i : i + 128], strict=True)
            ],
        )


@atexit.register
def reset_cache() -> None:
    """Close clients (tests and the CLI use this to release the embedded Qdrant folder lock)."""
    with _lock:
        for c in _clients.values():
            c.close()
        _clients.clear()
        _indexes.clear()
