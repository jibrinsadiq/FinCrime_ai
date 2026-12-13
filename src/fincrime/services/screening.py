"""Sanctions and PEP screening with RapidFuzz (decision D15).

Names are normalised (case, punctuation, company suffixes, word order) and compared with
RapidFuzz (normalised names have their tokens sorted, so this is a token-sort comparison).
Policy threshold: 88 (docs: Sanctions Screening Procedure).
"""

from __future__ import annotations

from rapidfuzz import fuzz, process
from sqlalchemy import select
from sqlalchemy.orm import Session

from fincrime.case.state import ScreeningHit
from fincrime.data.alert_rules import normalise_name
from fincrime.db.models import WatchlistEntry

THRESHOLD = 88.0


def _load(db: Session) -> tuple[list[str], list[tuple[str, str, str, str, str]]]:
    names: list[str] = []
    meta: list[tuple[str, str, str, str, str]] = []
    for w in db.scalars(select(WatchlistEntry)):
        for n in {w.name, *w.aliases}:
            names.append(normalise_name(n))
            meta.append((w.entry_id, w.list_type, w.name, w.country, w.program))
    return names, meta


def screen(
    db: Session, items: list[tuple[str, str]], threshold: float = THRESHOLD, list_type: str | None = None
) -> list[ScreeningHit]:
    """Screen (id, name) pairs. Returns the best match per watchlist entry at or above threshold."""
    names, meta = _load(db)
    hits: dict[tuple[str, str], ScreeningHit] = {}
    for sid, name in items:
        query = normalise_name(name)
        if not query:
            continue
        for _, score, idx in process.extract(
            query, names, scorer=fuzz.ratio, score_cutoff=threshold, limit=10
        ):
            entry_id, ltype, matched, country, program = meta[idx]
            if list_type and ltype != list_type:
                continue
            key = (sid, entry_id)
            if key not in hits or hits[key].score < score:
                hits[key] = ScreeningHit(
                    screened_name=name,
                    screened_id=sid,
                    entry_id=entry_id,
                    list_type=ltype,
                    matched_name=matched,
                    score=round(score, 1),
                    country=country,
                    program=program,
                )
    return sorted(hits.values(), key=lambda h: -h.score)
