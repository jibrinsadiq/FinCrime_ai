"""Stretch S.4: Neo4j graph store. Without a server, the exported rows are replayed through an in-memory
source that answers exactly like the Cypher queries; with NEO4J_TEST_URI set, a real Neo4j is loaded and
compared (e.g. `docker compose --profile neo4j up -d`, then NEO4J_TEST_URI=bolt://localhost:7687)."""

from __future__ import annotations

import os
from collections import defaultdict

import pytest

from fincrime.config import get_settings
from fincrime.services import graph, graph_store


class RowsSource:
    """In-memory stand-in for Neo4jSource, built only from graph_store.export_rows (what gets loaded)."""

    def __init__(self, rows):
        self.cust = {c["id"]: c for c in rows["customers"]}
        self.accts = defaultdict(list)
        self.owner = {}
        for a in rows["accounts"]:
            self.accts[a["customer_id"]].append(a["id"])
            self.owner[a["id"]] = a["customer_id"]
        self.cpt = {c["id"]: c for c in rows["counterparties"]}
        self.rels = sorted(rows["relationships"], key=lambda r: r["rid"])
        self.flows = defaultdict(list)
        for f in rows["flows"]:
            self.flows[f["acc"]].append(f)

    def customer(self, cid):
        c = self.cust.get(cid)
        return None if c is None else (c["is_pep"], c["customer_type"])

    def neighbourhood(self, cid):
        c = self.cust.get(cid)
        if c is None:
            return None
        rels = [(r["a"], r["b"], r["type"]) for r in self.rels if cid in (r["a"], r["b"])]
        accts = sorted(self.accts[cid])
        flows = []
        for f in sorted(
            (f for a in accts for f in self.flows[a]), key=lambda f: (f["acc"], f["cpt"], f["dir"])
        ):
            k = self.cpt[f["cpt"]]
            linked = k["linked_account_id"]
            flows.append(
                graph.Flow(
                    f["acc"],
                    f["cpt"],
                    f["dir"],
                    f["amount"],
                    f["n"],
                    f["sample"],
                    k["name"],
                    k["country"],
                    k["is_internal"],
                    linked,
                    self.owner.get(linked) if linked else None,
                )
            )
        return graph.Neighbourhood(c["is_pep"], c["customer_type"], rels, accts, flows)


def _subjects(golden):
    return list(dict.fromkeys(c for g in golden for c in g["subject_customer_ids"]))


def test_exported_rows_rebuild_identical_graphs(db, golden):
    rows = graph_store.export_rows(db)
    assert rows["customers"] and rows["flows"] and "full_name" not in rows["customers"][0]  # no names
    src = RowsSource(rows)
    for cid in _subjects(golden):
        a = graph.build(db, cid, 2, src=graph.SqlSource(db))
        b = graph.build(db, cid, 2, src=src)
        assert graph.signature(a) == graph.signature(b), cid


def test_backend_setting_selects_the_source(db, monkeypatch):
    assert isinstance(graph.source(db), graph.SqlSource)
    monkeypatch.setenv("GRAPH_BACKEND", "neo4j")
    get_settings.cache_clear()
    try:
        assert isinstance(graph.source(db), graph_store.Neo4jSource)
    finally:
        monkeypatch.delenv("GRAPH_BACKEND")
        get_settings.cache_clear()


@pytest.mark.skipif(not os.environ.get("NEO4J_TEST_URI"), reason="set NEO4J_TEST_URI to test a real Neo4j")
def test_real_neo4j_round_trip(db, golden, monkeypatch):
    monkeypatch.setenv("NEO4J_URI", os.environ["NEO4J_TEST_URI"])
    monkeypatch.setenv("NEO4J_PASSWORD", os.environ.get("NEO4J_TEST_PASSWORD", "fincrime-local-pass"))
    get_settings.cache_clear()
    try:
        counts = graph_store.load(db)
        assert counts["flows"] > 0
        src = graph_store.Neo4jSource()
        for cid in _subjects(golden):
            assert graph.signature(graph.build(db, cid, 2, src=graph.SqlSource(db))) == graph.signature(
                graph.build(db, cid, 2, src=src)
            ), cid
    finally:
        get_settings.cache_clear()
