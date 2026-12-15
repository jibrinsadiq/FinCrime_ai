"""Embeddings (decision D17 item 2): OpenAI `text-embedding-3-small`, cached on disk, with an offline
hashing embedder for tests and mock mode.

The cache is a small SQLite file keyed by (model, sha256(text)), so re-indexing an unchanged corpus
and re-running the retrieval evaluation make no API calls.
"""

from __future__ import annotations

import hashlib
import json
import math
import re
import sqlite3
from collections import Counter
from pathlib import Path
from typing import Protocol

from fincrime.config import Settings, get_settings
from fincrime.llm.client import LLMConfigError


class Embedder(Protocol):
    name: str
    dims: int

    def embed(self, texts: list[str]) -> list[list[float]]: ...


_WORD = re.compile(r"[a-z0-9]+")


class HashEmbedder:
    """Feature hashing of words and word pairs into a fixed-size unit vector (free, deterministic).

    It is lexical, not semantic: good enough to exercise the pipeline in tests, not a quality baseline.
    """

    def __init__(self, dims: int = 384) -> None:
        self.dims = dims
        self.name = f"hash-{dims}"

    def _vec(self, text: str) -> list[float]:
        words = _WORD.findall(text.lower())
        feats = Counter(words + [f"{a}_{b}" for a, b in zip(words, words[1:], strict=False)])
        v = [0.0] * self.dims
        for f, n in feats.items():
            h = int.from_bytes(hashlib.blake2b(f.encode(), digest_size=8).digest(), "big")
            v[h % self.dims] += (1.0 if (h >> 32) & 1 else -1.0) * (1 + math.log(n))
        norm = math.sqrt(sum(x * x for x in v)) or 1.0
        return [x / norm for x in v]

    def embed(self, texts: list[str]) -> list[list[float]]:
        return [self._vec(t) for t in texts]


class OpenAIEmbedder:
    def __init__(self, settings: Settings) -> None:
        if settings.openai_api_key is None:
            raise LLMConfigError("OPENAI_API_KEY is not set in .env")
        from langchain_openai import OpenAIEmbeddings

        self.name = settings.embed_model
        self.dims = {"text-embedding-3-large": 3072}.get(settings.embed_model, 1536)
        self._client = OpenAIEmbeddings(
            model=settings.embed_model,
            api_key=settings.openai_api_key,
            max_retries=settings.llm_max_retries,
            request_timeout=settings.llm_timeout_seconds,
        )

    def embed(self, texts: list[str]) -> list[list[float]]:
        return self._client.embed_documents(texts)


class CachedEmbedder:
    """Wraps an embedder with a persistent cache."""

    def __init__(self, inner: Embedder, cache_path: Path) -> None:
        self.inner = inner
        self.name = inner.name
        self.dims = inner.dims
        self.api_calls = 0
        cache_path.parent.mkdir(parents=True, exist_ok=True)
        self._db = sqlite3.connect(cache_path, check_same_thread=False)
        self._db.execute("CREATE TABLE IF NOT EXISTS emb (k TEXT PRIMARY KEY, v TEXT)")

    def _key(self, text: str) -> str:
        return hashlib.sha256(f"{self.name}\n{text}".encode()).hexdigest()

    def embed(self, texts: list[str]) -> list[list[float]]:
        keys = [self._key(t) for t in texts]
        found: dict[str, list[float]] = {}
        for i in range(0, len(keys), 500):
            batch = keys[i : i + 500]
            q = f"SELECT k, v FROM emb WHERE k IN ({','.join('?' * len(batch))})"
            found.update({k: json.loads(v) for k, v in self._db.execute(q, batch)})
        missing = list(dict.fromkeys(k for k in keys if k not in found))
        if missing:
            todo = {k: t for k, t in zip(keys, texts, strict=True) if k in set(missing)}
            items = list(todo.items())
            for i in range(0, len(items), 256):
                batch = items[i : i + 256]
                vecs = self.inner.embed([t for _, t in batch])
                self.api_calls += 1
                for (k, _), v in zip(batch, vecs, strict=True):
                    found[k] = v
                self._db.executemany(
                    "INSERT OR REPLACE INTO emb VALUES (?, ?)", [(k, json.dumps(found[k])) for k, _ in batch]
                )
            self._db.commit()
        return [found[k] for k in keys]


def get_embedder(settings: Settings | None = None, cache_dir: Path | None = None) -> Embedder:
    settings = settings or get_settings()
    provider = settings.embed_provider
    if provider == "auto":
        provider = "hash" if settings.app_mode == "mock" else "openai"
    inner: Embedder = HashEmbedder() if provider == "hash" else OpenAIEmbedder(settings)
    if cache_dir is None:
        return inner
    return CachedEmbedder(inner, cache_dir / "embedding_cache.sqlite")
