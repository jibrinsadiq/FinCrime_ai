"""GraphRAG (checklist 5.8, decision D17 item 6).

    question ─ entity linking ─┬─ graph neighbourhood (NetworkX + MENTIONED_IN document nodes)
                               └─ hybrid document search (typologies, regulation, policy)
                                   └─ merged context with citations to ids, transactions and DOC chunks

Entity linking finds ids written in the question (CUS-, ACC-, CPT-) and fuzzy-matches names of the
customers and counterparties in the subject's graph. Graph facts are serialised as short sentences,
each with the ids that support it, so an agent can cite a graph path the same way it cites a record.
Customers the user may not see are labelled "(restricted)", and documents are ACL-filtered.
"""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any

import networkx as nx
from rapidfuzz import fuzz
from sqlalchemy.orm import Session

from fincrime.auth.tokens import Principal
from fincrime.db.models import Customer
from fincrime.knowledge import acl
from fincrime.knowledge.index import build_index
from fincrime.knowledge.search import retrieve
from fincrime.services import access, graph

ID_RE = re.compile(r"\b(?:CUS|ACC|CPT)-\d{6}\b")


def add_document_nodes(g: nx.MultiDiGraph, db: Session, p: Principal, data_dir: Path) -> None:
    """Add Document nodes with MENTIONED_IN edges to the customers they are about (ACL-filtered)."""
    customers = {n for n, d in g.nodes(data=True) if d.get("kind") == "customer"}
    for c in build_index(db, data_dir).chunks:
        pl = c.payload
        hit = customers & set(pl["related_customer_ids"])
        if not hit or pl["status"] != "current" or not acl.can_read_payload(pl, p):
            continue
        g.add_node(c.chunk_id, kind="document", title=c.title, doc_type=pl["doc_type"])
        for cid in hit:
            g.add_edge(c.chunk_id, cid, key="mentioned_in", kind="mentioned_in")


def link_entities(text: str, names: dict[str, str], threshold: int = 88) -> list[str]:
    """Ids written in the text, plus nodes whose name appears in it (fuzzy, token-set match)."""
    found = list(dict.fromkeys(ID_RE.findall(text)))
    low = text.lower()
    for node, name in names.items():
        if node not in found and len(name or "") > 3 and fuzz.partial_ratio(name.lower(), low) >= threshold:
            found.append(node)
    return found


def graph_context(
    db: Session,
    p: Principal,
    data_dir: Path,
    customer_id: str,
    query: str,
    k_docs: int = 4,
    max_facts: int = 25,
) -> dict[str, Any]:
    g = graph.build(db, customer_id, 2)
    add_document_nodes(g, db, p, data_dir)
    visible = {n for n, d in g.nodes(data=True) if d.get("kind") == "customer" and access.visible(db, p, n)}

    def label(n: str) -> str:
        d = g.nodes[n]
        if d.get("kind") == "customer" and n not in visible:
            return f"{n} (restricted)"
        if d.get("kind") == "counterparty":
            return f"{n} ({d.get('name')}, {d.get('country')})"
        return n

    names = {n: d.get("name", "") for n, d in g.nodes(data=True) if d.get("kind") == "counterparty"}
    for n in visible:
        c = db.get(Customer, n)
        if c is not None:
            names[n] = c.full_name
    linked = [n for n in link_entities(query, names) if n in g]
    focus = set(linked) | {customer_id} | set(graph.subject_accounts(g, customer_id))

    facts: list[dict[str, Any]] = []
    for path in graph.shortest_paths_to_risk(db, g, customer_id)[:5]:
        facts.append(
            {
                "fact": f"{path['direction']} money path to {path['reason']}: "
                + " -> ".join(label(n) for n in path["path"]),
                "cites": [n for n in path["path"] if n in visible or not n.startswith("CUS-")],
            }
        )
    m = graph.money_graph(g)
    for cyc in graph.find_cycles(g, customer_id)[:3]:
        hops = list(zip(cyc, cyc[1:] + cyc[:1], strict=True))
        facts.append(
            {
                "fact": "money cycle: " + " -> ".join(label(n) for n in cyc + cyc[:1]),
                "cites": [m.edges[u, v]["sample_txn"] for u, v in hops],
            }
        )
    near = set(focus)
    for n in list(focus):
        if n in g:
            near |= set(nx.all_neighbors(g, n))
    edges = []
    for u, v, k, d in g.edges(keys=True, data=True):
        if u not in near and v not in near:
            continue
        if k == "money":
            edges.append(
                (
                    -d["amount_usd"],
                    f"{label(u)} sent {d['amount_usd']:,.0f} USD in {d['count']} payment(s) to {label(v)}",
                    [x for x in (u, v, d["sample_txn"]) if not (x.startswith("CUS-") and x not in visible)],
                )
            )
        elif k == "mentioned_in":
            edges.append((-1e12, f"{u} ({g.nodes[u]['title']}) mentions {label(v)}", [u]))
        elif k != "owns":
            edges.append(
                (-1e11, f"{label(u)} {k.replace('_', ' ')} {label(v)}", [x for x in (u, v) if x in visible])
            )
    for _, text, cites in sorted(edges, key=lambda e: e[0]):
        facts.append({"fact": text, "cites": cites})
    knowledge = (
        retrieve(build_index(db, data_dir), p, query, ["typology", "regulation", "policy"], k=k_docs)
        if query.strip()
        else []
    )
    return {
        "customer_id": customer_id,
        "linked_entities": [label(n) for n in linked],
        "graph": {
            "nodes": g.number_of_nodes(),
            "documents": sum(1 for _, d in g.nodes(data=True) if d.get("kind") == "document"),
        },
        "graph_facts": facts[:max_facts],
        "truncated": len(facts) > max_facts,
        "knowledge": [{k: r[k] for k in ("citation", "title", "section", "text")} for r in knowledge],
    }
