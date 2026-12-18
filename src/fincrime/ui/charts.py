"""Plotly figures for the analyst UI: SHAP factors, money-flow network, dashboard charts."""

from __future__ import annotations

import math
from typing import Any

import networkx as nx
import plotly.graph_objects as go

# Colour-blind-safe pair for up / down contributions, plus a neutral ink for text and edges.
UP = "#C0392B"  # pushes risk up
DOWN = "#2471A3"  # pushes risk down
INK = "#4A4A4A"
MUTED = "#C9CDD2"  # restricted customers and plain edges
NODE_COLOURS = {
    "customer": "#2471A3",
    "account": "#7D3C98",
    "counterparty": "#16A085",
}


def _layout(fig: go.Figure, height: int) -> go.Figure:
    fig.update_layout(
        height=height,
        margin={"l": 10, "r": 10, "t": 30, "b": 10},
        paper_bgcolor="rgba(0,0,0,0)",
        plot_bgcolor="rgba(0,0,0,0)",
        font={"size": 13},
    )
    return fig


def shap_bar(factors: list[dict[str, Any]], max_factors: int = 10) -> go.Figure:
    """Horizontal bars, biggest absolute contribution at the top; red raises risk, blue lowers it."""
    top = sorted(factors, key=lambda f: abs(f["shap"]), reverse=True)[:max_factors][::-1]
    labels = [f"{f.get('description') or f['feature']} = {_fmt(f['value'])}" for f in top]
    fig = go.Figure(
        go.Bar(
            x=[f["shap"] for f in top],
            y=labels,
            orientation="h",
            marker_color=[UP if f["shap"] > 0 else DOWN for f in top],
            hovertemplate="%{y}<br>SHAP %{x:+.3f} (log-odds)<extra></extra>",
        )
    )
    fig.update_xaxes(title="contribution to risk (log-odds)", zeroline=True, zerolinecolor=INK)
    fig.update_yaxes(automargin=True)
    return _layout(fig, 60 + 32 * len(top))


def _fmt(v: Any) -> str:
    if isinstance(v, float):
        return f"{v:,.2f}" if abs(v) < 1000 else f"{v:,.0f}"
    return str(v)


def network(graph: dict[str, Any]) -> go.Figure:
    """Money-flow and relationship graph. Subjects are large, evidence cited by the agents is outlined,
    restricted customers are grey; hover a diamond for the amount moved."""
    g = nx.DiGraph()
    for n in graph["nodes"]:
        g.add_node(n["id"], **n)
    for e in graph["edges"]:
        if e["source"] in g and e["target"] in g:
            g.add_edge(e["source"], e["target"], **e)
    if not g.nodes:
        return _layout(go.Figure(), 200)
    pos = _radial(g)

    traces: list[go.Scatter] = []
    for cited in (False, True):
        for kind in ("money", "rel"):
            xs: list[float | None] = []
            ys: list[float | None] = []
            for u, v, d in g.edges(data=True):
                if bool(d.get("cited")) != cited or (d["kind"] == "money") != (kind == "money"):
                    continue
                xs += [pos[u][0], pos[v][0], None]
                ys += [pos[u][1], pos[v][1], None]
            if xs:
                traces.append(
                    go.Scatter(
                        x=xs,
                        y=ys,
                        mode="lines",
                        line={
                            "width": 2.5 if cited else 1,
                            "color": UP if cited else MUTED,
                            "dash": "solid" if kind == "money" else "dot",
                        },
                        hoverinfo="skip",
                        name=("cited flow" if cited else "money flow")
                        if kind == "money"
                        else "relationship / ownership",
                        showlegend=True,
                    )
                )
    # Arrow heads and hover text at edge midpoints (money edges only).
    mx, my, mtext = [], [], []
    for u, v, d in g.edges(data=True):
        if d["kind"] != "money":
            continue
        mx.append((pos[u][0] + pos[v][0]) / 2)
        my.append((pos[u][1] + pos[v][1]) / 2)
        mtext.append(
            f"{u} → {v}<br>${(d.get('amount_usd') or 0):,.0f} in {d.get('count') or 0} txns"
            + (f"<br>e.g. {d['sample_txn']}" if d.get("sample_txn") else "")
        )
    if mx:
        traces.append(
            go.Scatter(
                x=mx,
                y=my,
                mode="markers",
                marker={"size": 6, "color": INK, "symbol": "diamond"},
                hovertemplate="%{text}<extra></extra>",
                text=mtext,
                name="flow details (hover)",
            )
        )
    for kind, colour in NODE_COLOURS.items():
        ns = [n for n, d in g.nodes(data=True) if d.get("kind") == kind]
        if not ns:
            continue
        d = [g.nodes[n] for n in ns]
        traces.append(
            go.Scatter(
                x=[pos[n][0] for n in ns],
                y=[pos[n][1] for n in ns],
                mode="markers+text",
                text=[x["id"] if x.get("subject") or x.get("cited") else "" for x in d],
                textposition="top center",
                hovertemplate="%{customdata}<extra></extra>",
                customdata=[_node_hover(x) for x in d],
                marker={
                    "size": [22 if x.get("subject") else 12 for x in d],
                    "color": [MUTED if x.get("restricted") else colour for x in d],
                    "line": {
                        "width": [3 if x.get("cited") or x.get("is_pep") else 1 for x in d],
                        "color": [
                            UP if x.get("cited") else ("#D4AC0D" if x.get("is_pep") else "white") for x in d
                        ],
                    },
                    "symbol": "circle" if kind != "account" else "square",
                },
                name={"customer": "customers", "account": "accounts", "counterparty": "counterparties"}[kind],
            )
        )
    fig = go.Figure(traces)
    fig.update_xaxes(visible=False)
    fig.update_yaxes(visible=False, scaleanchor="x")
    fig.update_layout(legend={"orientation": "h", "y": -0.05}, hovermode="closest")
    return _layout(fig, 560)


def _radial(g: nx.DiGraph) -> dict[str, tuple[float, float]]:
    """Subjects in the middle, then accounts and linked customers, counterparties on the outer ring.
    Each ring is ordered by neighbourhood so flows from one account sit together."""
    subjects = [n for n, d in g.nodes(data=True) if d.get("subject")]
    inner = [n for n, d in g.nodes(data=True) if not d.get("subject") and d.get("kind") != "counterparty"]
    outer = [n for n, d in g.nodes(data=True) if d.get("kind") == "counterparty"]
    pos: dict[str, tuple[float, float]] = {}

    def ring(nodes: list[str], radius: float, anchor: dict[str, float] | None = None) -> None:
        if anchor:
            nodes = sorted(nodes, key=lambda n: anchor.get(n, 0.0))
        for i, n in enumerate(nodes):
            a = 2 * math.pi * i / max(len(nodes), 1) + 0.3
            pos[n] = (radius * math.cos(a), radius * math.sin(a))

    ring(subjects, 0.0 if len(subjects) == 1 else 0.35)
    ring(inner, 1.0)
    angle = {n: math.atan2(y, x) for n, (x, y) in pos.items()}
    near = {}
    for n in outer:  # place each counterparty next to the account it trades with
        nbrs = [m for m in list(g.predecessors(n)) + list(g.successors(n)) if m in angle]
        near[n] = angle[nbrs[0]] if nbrs else 0.0
    ring(outer, 2.2, near)
    return pos


def _node_hover(n: dict[str, Any]) -> str:
    bits = [f"<b>{n['label'] or n['id']}</b>", n["kind"]]
    if n.get("label") and n["label"] != n["id"]:
        bits.append(n["id"])
    if n.get("country"):
        bits.append(f"country {n['country']}")
    if n.get("subject"):
        bits.append("case subject")
    if n.get("is_pep"):
        bits.append("PEP")
    if n.get("cited"):
        bits.append("cited as evidence")
    if n.get("restricted"):
        bits.append("outside your access")
    return "<br>".join(bits)


def bars(data: dict[str, float], title: str, colour: str = DOWN) -> go.Figure:
    items = sorted(data.items(), key=lambda kv: -kv[1])
    fig = go.Figure(
        go.Bar(
            x=[k for k, _ in items],
            y=[v for _, v in items],
            marker_color=colour,
            text=[f"{v:,.0f}" if v >= 10 else f"{v:g}" for _, v in items],
            textposition="outside",
            hovertemplate="%{x}: %{y}<extra></extra>",
        )
    )
    fig.update_layout(title={"text": title, "font": {"size": 14}})
    fig.update_yaxes(visible=False)
    return _layout(fig, 300)


def scatter_cost(per_case: list[dict[str, Any]]) -> go.Figure:
    """Cost against run time per case, one dot per case."""
    pts = [c for c in per_case if c.get("elapsed_s")]
    fig = go.Figure(
        go.Scatter(
            x=[c["elapsed_s"] for c in pts],
            y=[c["cost_usd"] for c in pts],
            mode="markers",
            marker={"size": 9, "color": DOWN, "opacity": 0.75},
            text=[c["case_id"] for c in pts],
            hovertemplate="%{text}<br>%{x:.0f} s · $%{y:.3f}<extra></extra>",
        )
    )
    fig.update_xaxes(title="run time (s)")
    fig.update_yaxes(title="cost (USD)", tickprefix="$")
    fig.update_layout(title={"text": "Cost and run time per case", "font": {"size": 14}})
    return _layout(fig, 320)
