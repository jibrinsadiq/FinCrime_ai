"""Neo4j graph store (stretch S.4, decision D24). Optional: GRAPH_BACKEND=neo4j.

`load(db)` copies the entity and money-flow graph from SQL into Neo4j; `Neo4jSource` reads a customer's
neighbourhood back for `fincrime.services.graph.build`, which assembles the same NetworkX graph as the
SQL path, so cycles, paths to risk, GraphRAG and the UI graph give the same answers on either backend.

Model (browse it in Neo4j Browser, http://localhost:7474):
    (:Customer {id, is_pep, customer_type})-[:OWNS]->(:Account {id, customer_id})
    (:Customer)-[:RELATED {type, rid}]->(:Customer)         director_of, ubo_of, shares_address ...
    (:Account)-[:PAID {amount_usd, count, sample_txn}]->(:Counterparty)   outgoing money, per account
    (:Counterparty)-[:PAID {...}]->(:Account)                              incoming money
    (:Counterparty {id, name, country, is_internal})-[:REPRESENTS]->(:Account)   our own accounts
Customer names and dates of birth are not copied (data minimisation): the graph needs ids and flags only.
Access control stays in the API and tools, which decide what a user may see before they read the graph.
"""

from __future__ import annotations

from functools import lru_cache
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from fincrime.config import get_settings
from fincrime.db.models import Account, Counterparty, Customer, CustomerRelationship, Transaction
from fincrime.services.graph import Flow, Neighbourhood

BATCH = 5_000
LABELS = ("Customer", "Account", "Counterparty")


@lru_cache
def _driver(uri: str, user: str, password: str) -> Any:
    from neo4j import GraphDatabase

    return GraphDatabase.driver(uri, auth=(user, password))


def driver() -> Any:
    s = get_settings()
    pw = s.neo4j_password.get_secret_value() if s.neo4j_password else ""
    return _driver(s.neo4j_uri, s.neo4j_user, pw)


def _batches(rows: list[dict[str, Any]]) -> Any:
    for i in range(0, len(rows), BATCH):
        yield rows[i : i + BATCH]


def export_rows(db: Session) -> dict[str, list[dict[str, Any]]]:
    """Everything the graph needs, as plain rows (no customer names)."""
    flows = db.execute(
        select(
            Transaction.account_id,
            Transaction.counterparty_id,
            Transaction.direction,
            func.sum(Transaction.amount_usd),
            func.count(),
            func.min(Transaction.txn_id),
        ).group_by(Transaction.account_id, Transaction.counterparty_id, Transaction.direction)
    ).all()
    return {
        "customers": [
            {"id": c.customer_id, "is_pep": c.is_pep, "customer_type": c.customer_type}
            for c in db.scalars(select(Customer))
        ],
        "accounts": [{"id": a.account_id, "customer_id": a.customer_id} for a in db.scalars(select(Account))],
        "counterparties": [
            {
                "id": c.counterparty_id,
                "name": c.name,
                "country": c.country,
                "is_internal": c.is_internal,
                "linked_account_id": c.linked_account_id if c.is_internal else None,
            }
            for c in db.scalars(select(Counterparty))
        ],
        "relationships": [
            {"rid": r.id, "a": r.from_customer_id, "b": r.to_customer_id, "type": r.relationship_type}
            for r in db.scalars(select(CustomerRelationship).order_by(CustomerRelationship.id))
        ],
        "flows": [
            {"acc": a, "cpt": c, "dir": d, "amount": float(t), "n": int(n), "sample": s}
            for a, c, d, t, n, s in flows
        ],
    }


def load(db: Session) -> dict[str, int]:
    """Replace the graph in Neo4j with the current SQL data. Returns node and edge counts."""
    rows = export_rows(db)
    database = get_settings().neo4j_database
    with driver().session(database=database) as s:
        for label in LABELS:
            s.run(
                f"CREATE CONSTRAINT {label.lower()}_id IF NOT EXISTS FOR (n:{label}) REQUIRE n.id IS UNIQUE"
            )
        s.run(
            "MATCH (n) WHERE n:Customer OR n:Account OR n:Counterparty "
            "CALL (n) { DETACH DELETE n } IN TRANSACTIONS OF 10000 ROWS"
        )
        for b in _batches(rows["customers"]):
            s.run(
                "UNWIND $rows AS r "
                "CREATE (:Customer {id: r.id, is_pep: r.is_pep, customer_type: r.customer_type})",
                rows=b,
            )
        for b in _batches(rows["accounts"]):
            s.run(
                "UNWIND $rows AS r MATCH (c:Customer {id: r.customer_id}) "
                "CREATE (c)-[:OWNS]->(:Account {id: r.id, customer_id: r.customer_id})",
                rows=b,
            )
        for b in _batches(rows["counterparties"]):
            s.run(
                "UNWIND $rows AS r CREATE (k:Counterparty {id: r.id, name: r.name, country: r.country, "
                "is_internal: r.is_internal}) "
                "WITH k, r WHERE r.linked_account_id IS NOT NULL "
                "MATCH (a:Account {id: r.linked_account_id}) CREATE (k)-[:REPRESENTS]->(a)",
                rows=b,
            )
        for b in _batches(rows["relationships"]):
            s.run(
                "UNWIND $rows AS r MATCH (a:Customer {id: r.a}), (b:Customer {id: r.b}) "
                "CREATE (a)-[:RELATED {type: r.type, rid: r.rid}]->(b)",
                rows=b,
            )
        for direction, pattern in (("out", "(a)-[:PAID {p}]->(k)"), ("in", "(k)-[:PAID {p}]->(a)")):
            props = "amount_usd: r.amount, count: r.n, sample_txn: r.sample"
            for b in _batches([f for f in rows["flows"] if f["dir"] == direction]):
                s.run(
                    "UNWIND $rows AS r MATCH (a:Account {id: r.acc}), (k:Counterparty {id: r.cpt}) "
                    f"CREATE {pattern.replace('{p}', '{' + props + '}')}",
                    rows=b,
                )
    return {k: len(v) for k, v in rows.items()}


class Neo4jSource:
    """Reads one customer's neighbourhood per call, in the same order as the SQL source."""

    def __init__(self) -> None:
        self.database = get_settings().neo4j_database

    def _run(self, query: str, **params: Any) -> list[Any]:
        with driver().session(database=self.database) as s:
            return list(s.run(query, **params))

    def customer(self, customer_id: str) -> tuple[bool, str] | None:
        rec = self._run(
            "MATCH (c:Customer {id: $id}) RETURN c.is_pep AS p, c.customer_type AS t", id=customer_id
        )
        return (rec[0]["p"], rec[0]["t"]) if rec else None

    def neighbourhood(self, customer_id: str) -> Neighbourhood | None:
        with driver().session(database=self.database) as s:
            c = s.run(
                "MATCH (c:Customer {id: $id}) RETURN c.is_pep AS p, c.customer_type AS t", id=customer_id
            ).single()
            if c is None:
                return None
            rels = [
                (r["a"], r["b"], r["t"])
                for r in s.run(
                    "MATCH (c:Customer {id: $id})-[r:RELATED]-(:Customer) "
                    "RETURN startNode(r).id AS a, endNode(r).id AS b, r.type AS t ORDER BY r.rid",
                    id=customer_id,
                )
            ]
            accts = [
                r["id"]
                for r in s.run(
                    "MATCH (:Customer {id: $id})-[:OWNS]->(a:Account) RETURN a.id AS id ORDER BY a.id",
                    id=customer_id,
                )
            ]
            flows = [
                Flow(
                    r["acc"],
                    r["cpt"],
                    r["dir"],
                    r["amount"],
                    r["n"],
                    r["sample"],
                    r["name"],
                    r["country"],
                    r["internal"],
                    r["linked"],
                    r["owner"],
                )
                for r in s.run(
                    "MATCH (:Customer {id: $id})-[:OWNS]->(a:Account)-[p:PAID]-(k:Counterparty) "
                    "OPTIONAL MATCH (k)-[:REPRESENTS]->(la:Account) "
                    "RETURN a.id AS acc, k.id AS cpt, "
                    "CASE WHEN startNode(p) = a THEN 'out' ELSE 'in' END AS dir, "
                    "p.amount_usd AS amount, p.count AS n, p.sample_txn AS sample, k.name AS name, "
                    "k.country AS country, k.is_internal AS internal, "
                    "la.id AS linked, la.customer_id AS owner "
                    "ORDER BY acc, cpt, dir",
                    id=customer_id,
                )
            ]
        return Neighbourhood(c["p"], c["t"], rels, accts, flows)
