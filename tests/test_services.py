from __future__ import annotations

import pytest

from fincrime.auth import policy
from fincrime.config import get_settings
from fincrime.knowledge.search import search
from fincrime.services import graph, rules, screening
from fincrime.services.preprocess import preprocess
from tests.helpers import principal


def _g(golden, pattern):
    return next(x for x in golden if x["pattern"] == pattern)


def test_rules_find_structuring(db, golden):
    g = _g(golden, "structuring")
    hits = {h.rule_id for h in rules.run_rules(db, g["primary_account_ids"][0])}
    assert "R1_STRUCTURING" in hits


def test_screening_finds_planted_sanctions_counterparty(db, golden):
    g = _g(golden, "sanctions_exposure")
    name = g["expected_tools"][0]["params"]["name"]
    hits = screening.screen(db, [("x", name)])
    assert hits and hits[0].list_type == "sanctions" and hits[0].score >= 88


def test_screening_tolerates_word_order_and_case(db):
    from sqlalchemy import select

    from fincrime.db.models import WatchlistEntry

    w = db.scalars(select(WatchlistEntry).where(WatchlistEntry.list_type == "sanctions")).first()
    flipped = " ".join(reversed(w.name.split())).upper()
    assert any(h.entry_id == w.entry_id for h in screening.screen(db, [("x", flipped)]))


@pytest.mark.parametrize("pattern", ["round_tripping", "layering_shell"])
def test_graph_finds_cycles_only_where_planted(db, golden, pattern):
    g = _g(golden, pattern)
    assert graph.metrics(db, g["subject_customer_ids"][0]).cycles
    clean = next(x for x in golden if x["pattern"] == "none")
    assert not graph.metrics(db, clean["subject_customer_ids"][0]).cycles


def test_preprocess_respects_abac(db, golden, users):
    g = _g(golden, "pep_unusual_activity")
    with pytest.raises(policy.PermissionDenied):
        preprocess(db, principal(users["USR-003"]), g["case_id"])  # no PEP clearance
    case = preprocess(db, principal(users["USR-004"]), g["case_id"])
    assert case.risk is not None and case.deterministic.screening_hits


def test_knowledge_search_cites_and_filters_by_role(db, users):
    data_dir = get_settings().active_data_dir()
    res = search(
        db, principal(users["USR-001"]), data_dir, "cash reporting threshold structuring", ["policy"]
    )
    assert res and res[0]["citation"].startswith("DOC-") and "#" in res[0]["citation"]
    assert search(db, principal(users["USR-001"]), data_dir, "case outcome", ["past_case"]) == []
    assert search(db, principal(users["USR-004"]), data_dir, "case outcome", ["past_case"])
