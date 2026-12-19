"""Entity and money-flow graph around a customer (NetworkX, decision D7).

Nodes: customers (CUS-), accounts (ACC-) and external counterparties (CPT-). Internal counterparties
are mapped to the account they represent, so transfers between our own customers join up.
Edges: OWNS (customer -> account), money edges (sender -> receiver, aggregated amount and count) and
relationship edges (director_of, ubo_of, shares_address, shares_device).

Stretch S.4: the neighbourhood can be read from Neo4j instead of SQL (GRAPH_BACKEND=neo4j, loaded with
`fincrime neo4j-load`); it is assembled into the same NetworkX graph, so every analysis gives the same answer.
"""

from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass
from typing import Any, Protocol

import networkx as nx
from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session

from fincrime.case.state import GraphMetrics
from fincrime.config import get_settings
from fincrime.db.models import Account, Counterparty, Customer, CustomerRelationship, Transaction
from fincrime.services.screening import screen

OFFSHORE = {"VG", "KY", "SC", "PA"}


@dataclass
class Flow:
    """Money between one of our accounts and a counterparty, aggregated per direction."""

    account_id: str
    counterparty_id: str
    direction: str  # in | out
    total_usd: float
    count: int
    sample_txn: str
    cpt_name: str
    cpt_country: str
    cpt_internal: bool
    linked_account_id: str | None  # internal counterparties stand for one of our accounts
    linked_owner: str | None  # that account's customer


@dataclass
class Neighbourhood:
    is_pep: bool
    customer_type: str
    relationships: list[tuple[str, str, str]]  # (from customer, to customer, type)
    accounts: list[str]
    flows: list[Flow]


class GraphSource(Protocol):
    """Where the graph is read from: SQL (NetworkX backend, D7) or Neo4j (stretch S.4)."""

    def customer(self, customer_id: str) -> tuple[bool, str] | None: ...  # (is_pep, customer_type)

    def neighbourhood(self, customer_id: str) -> Neighbourhood | None: ...


class SqlSource:
    def __init__(self, db: Session) -> None:
        self.db = db
        self._cpts: dict[str, Counterparty] = {}

    def customer(self, customer_id: str) -> tuple[bool, str] | None:
        c = self.db.get(Customer, customer_id)
        return None if c is None else (c.is_pep, c.customer_type)

    def neighbourhood(self, customer_id: str) -> Neighbourhood | None:
        db = self.db
        c = db.get(Customer, customer_id)
        if c is None:
            return None
        rels = [
            (r.from_customer_id, r.to_customer_id, r.relationship_type)
            for r in db.scalars(
                select(CustomerRelationship).where(
                    or_(
                        CustomerRelationship.from_customer_id == customer_id,
                        CustomerRelationship.to_customer_id == customer_id,
                    )
                )
            )
        ]
        accts = [a.account_id for a in db.scalars(select(Account).where(Account.customer_id == customer_id))]
        flows: list[Flow] = []
        if accts:
            rows = db.execute(
                select(
                    Transaction.account_id,
                    Transaction.counterparty_id,
                    Transaction.direction,
                    func.sum(Transaction.amount_usd),
                    func.count(),
                    func.min(Transaction.txn_id),
                )
                .where(Transaction.account_id.in_(accts))
                .group_by(Transaction.account_id, Transaction.counterparty_id, Transaction.direction)
                .order_by(Transaction.account_id, Transaction.counterparty_id, Transaction.direction)
            ).all()
            for acc_id, cpt_id, direction, total, n, sample in rows:
                cpt = self._cpts.get(cpt_id) or db.get(Counterparty, cpt_id)
                self._cpts[cpt_id] = cpt
                linked = cpt.linked_account_id if cpt.is_internal else None
                owner = db.get(Account, linked).customer_id if linked else None
                flows.append(
                    Flow(
                        acc_id,
                        cpt_id,
                        direction,
                        total,
                        n,
                        sample,
                        cpt.name,
                        cpt.country,
                        cpt.is_internal,
                        linked,
                        owner,
                    )
                )
        return Neighbourhood(c.is_pep, c.customer_type, rels, accts, flows)


def source(db: Session) -> GraphSource:
    if get_settings().graph_backend == "neo4j":
        from fincrime.services.graph_store import Neo4jSource

        return Neo4jSource()
    return SqlSource(db)


def build(db: Session, customer_id: str, hops: int = 2, src: GraphSource | None = None) -> nx.MultiDiGraph:
    """The customer's neighbourhood as a NetworkX graph, read from SQL or Neo4j (GRAPH_BACKEND)."""
    src = src or source(db)
    g = nx.MultiDiGraph()
    seen_customers: set[str] = set()
    frontier = {customer_id}
    for _ in range(hops):
        new: set[str] = set()
        for cid in frontier - seen_customers:
            seen_customers.add(cid)
            nb = src.neighbourhood(cid)
            if nb is None:
                continue
            g.add_node(cid, kind="customer", is_pep=nb.is_pep, customer_type=nb.customer_type)
            for a, b, rtype in nb.relationships:
                g.add_edge(a, b, key=rtype, kind=rtype)
                new |= {a, b}
            for acc in nb.accounts:
                g.add_node(acc, kind="account", customer_id=cid)
                g.add_edge(cid, acc, key="owns", kind="owns")
            for f in nb.flows:
                if f.cpt_internal and f.linked_account_id:
                    other = f.linked_account_id
                    g.add_node(other, kind="account", customer_id=f.linked_owner)
                    g.add_edge(f.linked_owner, other, key="owns", kind="owns")
                    new.add(f.linked_owner)  # type: ignore[arg-type]
                else:
                    other = f.counterparty_id
                    g.add_node(other, kind="counterparty", name=f.cpt_name, country=f.cpt_country)
                src_n, dst = (f.account_id, other) if f.direction == "out" else (other, f.account_id)
                amount = round(f.total_usd, 2)
                if g.has_edge(src_n, dst, key="money"):
                    # Both legs of an internal transfer give the same edge: keep the larger side, whatever
                    # the order the customers were visited in (so both backends agree exactly).
                    e = g.edges[src_n, dst, "money"]
                    if (amount, -f.count, f.sample_txn) > (e["amount_usd"], -e["count"], e["sample_txn"]):
                        e.update(amount_usd=amount, count=f.count, sample_txn=f.sample_txn)
                else:
                    g.add_edge(
                        src_n,
                        dst,
                        key="money",
                        kind="money",
                        amount_usd=amount,
                        count=f.count,
                        sample_txn=f.sample_txn,
                    )
        frontier = new
    for cid in frontier - seen_customers:  # outer ring: label only
        c = src.customer(cid)
        if c is not None:
            g.add_node(cid, kind="customer", is_pep=c[0], customer_type=c[1])
    return g


def signature(g: nx.MultiDiGraph) -> tuple[frozenset[Any], frozenset[Any]]:
    """Order-independent fingerprint of a graph (nodes and edges with their data), to compare backends."""
    nodes = frozenset((n, tuple(sorted(d.items()))) for n, d in g.nodes(data=True))
    edges = frozenset((u, v, k, tuple(sorted(d.items()))) for u, v, k, d in g.edges(keys=True, data=True))
    return nodes, edges


def money_graph(g: nx.MultiDiGraph) -> nx.DiGraph:
    m = nx.DiGraph()
    for u, v, k, d in g.edges(keys=True, data=True):
        if k == "money":
            m.add_edge(u, v, **d)
    return m


def subject_accounts(g: nx.MultiDiGraph, customer_id: str) -> list[str]:
    return [v for _, v, d in g.out_edges(customer_id, data=True) if d.get("kind") == "owns"]


def find_cycles(
    g: nx.MultiDiGraph, customer_id: str, max_len: int = 6, min_amount_usd: float = 5_000
) -> list[list[str]]:
    """Material money cycles through the customer's accounts.

    A cycle only counts if every hop moved at least `min_amount_usd`, which filters out the
    coincidental loops created by everyday spending at shared merchants.
    """
    m = money_graph(g)
    mine = set(subject_accounts(g, customer_id))
    found = []
    for c in nx.simple_cycles(m, length_bound=max_len):
        if len(c) < 3 or not mine & set(c):
            continue
        weakest = min(m.edges[u, v]["amount_usd"] for u, v in zip(c, c[1:] + c[:1], strict=True))
        if weakest >= min_amount_usd:
            found.append((weakest, c))
    return [c for _, c in sorted(found, key=lambda x: (-x[0], len(x[1])))][:10]


def risk_nodes(db: Session, g: nx.MultiDiGraph) -> dict[str, str]:
    s = get_settings()
    out: dict[str, str] = {}
    cpts = [(n, d["name"]) for n, d in g.nodes(data=True) if d.get("kind") == "counterparty"]
    for h in screen(db, cpts, list_type="sanctions"):
        out[h.screened_id] = f"sanctions match {h.entry_id}"
    for n, d in g.nodes(data=True):
        if d.get("kind") == "counterparty" and d.get("country") in s.high_risk_countries:
            out.setdefault(n, f"high-risk jurisdiction {d['country']}")
        elif d.get("kind") == "counterparty" and d.get("country") in OFFSHORE:
            out.setdefault(n, f"offshore jurisdiction {d['country']}")
        elif d.get("kind") == "customer" and d.get("is_pep"):
            out.setdefault(n, "politically exposed person")
        elif d.get("kind") == "counterparty" and "exchange" in d.get("name", "").lower():
            out.setdefault(n, "crypto exchange")
    return out


def shortest_paths_to_risk(
    db: Session, g: nx.MultiDiGraph, customer_id: str, cutoff: int = 4
) -> list[dict[str, Any]]:
    targets = risk_nodes(db, g)
    m = money_graph(g)
    paths = []
    for acc in subject_accounts(g, customer_id):
        if acc not in m:
            continue
        for graph, direction in ((m, "outbound"), (m.reverse(copy=False), "inbound")):
            lengths = nx.single_source_shortest_path(graph, acc, cutoff=cutoff)
            for t, reason in targets.items():
                if t in lengths and t != acc:
                    p = lengths[t] if direction == "outbound" else list(reversed(lengths[t]))
                    paths.append({"path": p, "direction": direction, "reason": reason})
    paths.sort(key=lambda x: len(x["path"]))
    return paths[:10]


def metrics(db: Session, customer_id: str, hops: int = 2) -> GraphMetrics:
    g = build(db, customer_id, hops)
    m = money_graph(g)
    accs = subject_accounts(g, customer_id)
    fan_in = len({u for a in accs if a in m for u in m.predecessors(a)})
    fan_out = len({v for a in accs if a in m for v in m.successors(a)})
    linked = sorted(n for n, d in g.nodes(data=True) if d.get("kind") == "customer" and n != customer_id)
    return GraphMetrics(
        customer_id=customer_id,
        nodes=g.number_of_nodes(),
        edges=g.number_of_edges(),
        cycles=find_cycles(g, customer_id),
        fan_in=fan_in,
        fan_out=fan_out,
        risk_paths=[p["path"] for p in shortest_paths_to_risk(db, g, customer_id)],
        linked_customers=linked,
    )


def summary(g: nx.MultiDiGraph, customer_id: str, visible: set[str], max_edges: int = 60) -> dict[str, Any]:
    """Agent-facing view: customers the user cannot see are shown as 'restricted'."""

    def label(n: str) -> str:
        d = g.nodes[n]
        if d.get("kind") == "customer" and n not in visible:
            return f"{n} (restricted)"
        return n

    edges = []
    for u, v, k, d in g.edges(keys=True, data=True):
        edges.append(
            {
                "from": label(u),
                "to": label(v),
                "kind": d.get("kind"),
                **({"amount_usd": d["amount_usd"], "count": d["count"]} if k == "money" else {}),
            }
        )
    edges.sort(key=lambda e: -e.get("amount_usd", 1e12))
    nodes = defaultdict(list)
    for n, d in g.nodes(data=True):
        nodes[d.get("kind", "other")].append(
            {
                "id": label(n),
                **({"name": d["name"], "country": d["country"]} if d.get("kind") == "counterparty" else {}),
            }
        )
    return {
        "customer_id": customer_id,
        "node_counts": {k: len(v) for k, v in nodes.items()},
        "counterparties": nodes["counterparty"][:40],
        "edges": edges[:max_edges],
        "truncated": len(edges) > max_edges,
    }
