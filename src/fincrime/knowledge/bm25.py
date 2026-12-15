"""Okapi BM25 keyword scoring (decision D17 item 3). Small corpus, so it lives in memory."""

from __future__ import annotations

import math
import re
from collections import Counter

STOP = {
    "the", "a", "an", "and", "or", "of", "to", "in", "for", "on", "is", "are", "with", "by", "be",
    "this", "that", "what", "which", "when", "how", "should", "do", "does", "it", "its", "as", "at",
    "from", "we", "our", "must", "can", "any", "if", "who", "there", "they", "their", "has", "have",
}  # fmt: skip


def tokens(text: str) -> list[str]:
    return [t for t in re.findall(r"[a-z0-9]+", text.lower()) if t not in STOP and len(t) > 1]


class BM25:
    def __init__(self, docs: list[str], k1: float = 1.5, b: float = 0.75) -> None:
        self.k1, self.b = k1, b
        self.tf = [Counter(tokens(d)) for d in docs]
        self.len = [sum(c.values()) for c in self.tf]
        self.avg = (sum(self.len) / len(self.len)) if self.len else 1.0
        df = Counter(t for c in self.tf for t in c)
        n = len(docs)
        self.idf = {t: math.log(1 + (n - f + 0.5) / (f + 0.5)) for t, f in df.items()}

    def score(self, query: str, i: int) -> float:
        tf, dl = self.tf[i], self.len[i]
        s = 0.0
        for t in set(tokens(query)):
            f = tf.get(t, 0)
            if f:
                s += self.idf[t] * f * (self.k1 + 1) / (f + self.k1 * (1 - self.b + self.b * dl / self.avg))
        return s

    def top(self, query: str, candidates: list[int], k: int) -> list[tuple[int, float]]:
        scored = [(i, self.score(query, i)) for i in candidates]
        scored = [x for x in scored if x[1] > 0]
        scored.sort(key=lambda x: -x[1])
        return scored[:k]
