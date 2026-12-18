"""Tool registry: typed tools, per-agent allowlists, case scoping, idempotency and audit.

Every tool call:
1. must be on the calling agent's allowlist (enforced here, not by the prompt);
2. runs as the analyst (ABAC via services.access), so agents inherit the user's data scope;
3. must stay inside the case (subjects, their accounts and graph neighbours);
4. is idempotent: the same (case, agent, tool, params) returns the cached result;
5. is written to the hash-chained audit log, allowed or denied;
6. has its result scanned for prompt-injection text (Day 7): flagged results reach the model wrapped
   as untrusted data with a warning, and the flag is kept on the tool-call record;
7. is stored with PII-redacted parameters (the cache key uses the real ones).
"""

from __future__ import annotations

import hashlib
import json
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any

from pydantic import BaseModel, Field, model_validator
from sqlalchemy import select
from sqlalchemy.orm import Session

from fincrime.audit.log import record
from fincrime.auth import policy
from fincrime.auth.tokens import Principal
from fincrime.case.state import InvestigationCase, ToolCallRecord
from fincrime.config import get_settings
from fincrime.db.models import Account, Counterparty, CustomerRelationship, KYCProfile, Transaction
from fincrime.guardrails import injection
from fincrime.guardrails.pii import redact_obj, redacted_digests
from fincrime.knowledge import search as ks
from fincrime.services import access, graph, rules, screening

MAX_RESULT_CHARS = 12_000


class ToolDenied(Exception):
    pass


@dataclass
class ToolContext:
    db: Session
    principal: Principal
    case: InvestigationCase
    agent: str
    data_dir: Path = field(default_factory=lambda: get_settings().active_data_dir())
    cache: dict[str, str] = field(default_factory=dict)
    max_tool_calls: int = field(default_factory=lambda: get_settings().agent_max_steps)
    prompt_version: str | None = None
    model: str | None = None
    first_call: int = -1  # index into case.tool_calls where this invocation started (per-run budget)

    def __post_init__(self) -> None:
        if self.first_call < 0:
            self.first_call = len(self.case.tool_calls)

    @property
    def scope_customers(self) -> set[str]:
        linked = {c for g in self.case.deterministic.graph for c in g.linked_customers}
        return set(self.case.subject_customer_ids) | linked

    def scope_accounts(self) -> set[str]:
        return set(
            self.db.scalars(select(Account.account_id).where(Account.customer_id.in_(self.scope_customers)))
        )


# ----------------------------------------------------------------------------- arguments
class AccountArgs(BaseModel):
    account_id: str = Field(pattern=r"^ACC-\d{6}$")


class TxnArgs(BaseModel):
    account_id: str | None = Field(default=None, pattern=r"^ACC-\d{6}$")
    account_ids: list[str] = Field(
        default_factory=list,
        max_length=10,
        description="Several accounts in one call (multi-account cases); results carry account_id",
    )
    date_from: datetime | None = None
    date_to: datetime | None = None
    direction: str | None = Field(default=None, pattern="^(in|out)$")
    min_amount_usd: float | None = Field(default=None, ge=0)
    limit: int = Field(default=50, ge=1, le=200, description="Per account")

    @model_validator(mode="after")
    def _some_account(self) -> TxnArgs:
        for a in self.account_ids:
            AccountArgs(account_id=a)  # same id format check
        if not self.account_id and not self.account_ids:
            raise ValueError("give account_id or account_ids")
        return self

    def accounts(self) -> list[str]:
        return list(dict.fromkeys(([self.account_id] if self.account_id else []) + self.account_ids))


class CustomerArgs(BaseModel):
    customer_id: str = Field(pattern=r"^CUS-\d{6}$")


class GraphArgs(CustomerArgs):
    hops: int = Field(default=2, ge=1, le=2)


class ScreenArgs(BaseModel):
    name: str = Field(min_length=2, max_length=120)


class QueryArgs(BaseModel):
    query: str = Field(min_length=2, max_length=300)


class GraphRagArgs(CustomerArgs):
    query: str = Field(default="", max_length=300, description="Question or names to link, e.g. a typology")


class NoArgs(BaseModel):
    pass


# ----------------------------------------------------------------------------- tool functions
def _in_scope_account(ctx: ToolContext, account_id: str) -> Account:
    acct = access.account(ctx.db, ctx.principal, account_id)
    if acct.customer_id not in ctx.scope_customers:
        raise ToolDenied(f"{account_id} is outside this case")
    return acct


def _in_scope_customer(ctx: ToolContext, customer_id: str):
    if customer_id not in ctx.scope_customers:
        raise ToolDenied(f"{customer_id} is outside this case")
    return access.customer(ctx.db, ctx.principal, customer_id)


def get_transactions(ctx: ToolContext, a: TxnArgs) -> Any:
    accounts = a.accounts()
    for acc in accounts:
        _in_scope_account(ctx, acc)
    if len(accounts) == 1:
        return _account_transactions(ctx, a, accounts[0], with_account=False)
    return [row for acc in accounts for row in _account_transactions(ctx, a, acc, with_account=True)]


def _account_transactions(ctx: ToolContext, a: TxnArgs, account_id: str, with_account: bool) -> list:
    q = (
        select(Transaction, Counterparty.name)
        .join(Counterparty, Counterparty.counterparty_id == Transaction.counterparty_id)
        .where(Transaction.account_id == account_id)
    )
    if a.date_from:
        q = q.where(Transaction.timestamp >= a.date_from)
    if a.date_to:
        q = q.where(Transaction.timestamp <= a.date_to)
    if a.direction:
        q = q.where(Transaction.direction == a.direction)
    if a.min_amount_usd is not None:
        q = q.where(Transaction.amount_usd >= a.min_amount_usd)
    rows = ctx.db.execute(q.order_by(Transaction.amount_usd.desc()).limit(a.limit)).all()
    out = [
        {
            **({"account_id": account_id} if with_account else {}),
            "txn_id": t.txn_id,
            "timestamp": t.timestamp.isoformat(),
            "direction": t.direction,
            "amount": t.amount,
            "currency": t.currency,
            "amount_usd": t.amount_usd,
            "channel": t.channel,
            "country": t.country,
            "counterparty_id": t.counterparty_id,
            "counterparty_name": name,
            "reference": t.reference,
        }
        for t, name in rows
    ]
    return sorted(out, key=lambda x: x["timestamp"])


def get_account_profile(ctx: ToolContext, a: AccountArgs) -> Any:
    acct = _in_scope_account(ctx, a.account_id)
    months: dict[str, dict[str, float]] = {}
    for t in ctx.db.scalars(select(Transaction).where(Transaction.account_id == a.account_id)):
        m = months.setdefault(t.timestamp.strftime("%Y-%m"), {"in_usd": 0.0, "out_usd": 0.0, "count": 0})
        m[f"{t.direction}_usd"] += t.amount_usd
        m["count"] += 1
    return {
        "account_id": acct.account_id,
        "customer_id": acct.customer_id,
        "type": acct.account_type,
        "currency": acct.currency,
        "opened": str(acct.opened_date),
        "status": acct.status,
        "expected_monthly_volume": acct.expected_monthly_volume,
        "monthly": {k: {kk: round(vv, 2) for kk, vv in v.items()} for k, v in sorted(months.items())},
    }


def run_typology_rules(ctx: ToolContext, a: AccountArgs) -> Any:
    _in_scope_account(ctx, a.account_id)
    return [h.model_dump() for h in rules.run_rules(ctx.db, a.account_id)]


def _visible_set(ctx: ToolContext, g) -> set[str]:
    return {
        n
        for n, d in g.nodes(data=True)
        if d.get("kind") == "customer" and access.visible(ctx.db, ctx.principal, n)
    }


def get_entity_graph(ctx: ToolContext, a: GraphArgs) -> Any:
    _in_scope_customer(ctx, a.customer_id)
    g = graph.build(ctx.db, a.customer_id, a.hops)
    return graph.summary(g, a.customer_id, _visible_set(ctx, g))


def find_cycles(ctx: ToolContext, a: CustomerArgs) -> Any:
    _in_scope_customer(ctx, a.customer_id)
    g = graph.build(ctx.db, a.customer_id, 2)
    m = graph.money_graph(g)
    cycles = graph.find_cycles(g, a.customer_id)
    return [
        {
            "cycle": c,
            "hops": [
                {
                    "from": u,
                    "to": v,
                    "amount_usd": m.edges[u, v]["amount_usd"],
                    "sample_txn": m.edges[u, v]["sample_txn"],
                }
                for u, v in zip(c, c[1:] + c[:1], strict=True)
            ],
        }
        for c in cycles
    ]


def shortest_path_to_risk(ctx: ToolContext, a: CustomerArgs) -> Any:
    _in_scope_customer(ctx, a.customer_id)
    g = graph.build(ctx.db, a.customer_id, 2)
    return graph.shortest_paths_to_risk(ctx.db, g, a.customer_id)


def get_customer_kyc(ctx: ToolContext, a: CustomerArgs) -> Any:
    c = _in_scope_customer(ctx, a.customer_id)
    k = ctx.db.scalars(select(KYCProfile).where(KYCProfile.customer_id == a.customer_id)).first()
    rels = ctx.db.scalars(
        select(CustomerRelationship).where(
            (CustomerRelationship.from_customer_id == a.customer_id)
            | (CustomerRelationship.to_customer_id == a.customer_id)
        )
    )
    view = policy.customer_view(ctx.principal, c)
    view = {k2: (str(v) if hasattr(v, "isoformat") else v) for k2, v in view.items()}
    accounts = [
        {
            "account_id": x.account_id,
            "type": x.account_type,
            "currency": x.currency,
            "opened": str(x.opened_date),
            "expected_monthly_volume": x.expected_monthly_volume,
        }
        for x in ctx.db.scalars(select(Account).where(Account.customer_id == a.customer_id))
    ]
    return {
        "customer": view,
        "accounts": accounts,
        "kyc": None
        if k is None
        else {
            "kyc_id": k.kyc_id,
            "review_date": str(k.review_date),
            "next_review_due": str(k.next_review_due),
            "source_of_funds": k.source_of_funds,
            "source_of_wealth": k.source_of_wealth,
            "expected_activity": k.expected_activity,
            "id_document_type": k.id_document_type,
            "id_verified": k.id_verified,
            "ubo_ids": k.ubo_ids,
            "notes": k.notes,
        },
        "relationships": [
            {"from": r.from_customer_id, "to": r.to_customer_id, "type": r.relationship_type} for r in rels
        ],
    }


def screen_sanctions_pep(ctx: ToolContext, a: ScreenArgs) -> Any:
    return [h.model_dump() for h in screening.screen(ctx.db, [("query", a.name)])]


def search_adverse_media(ctx: ToolContext, a: CustomerArgs) -> Any:
    _in_scope_customer(ctx, a.customer_id)
    return ks.search(
        ctx.db, ctx.principal, ctx.data_dir, "", ["adverse_media"], k=5, related_customer_id=a.customer_id
    )


def search_regulations(ctx: ToolContext, a: QueryArgs) -> Any:
    return ks.search(ctx.db, ctx.principal, ctx.data_dir, a.query, ["regulation", "typology"])


def search_policies(ctx: ToolContext, a: QueryArgs) -> Any:
    return ks.search(ctx.db, ctx.principal, ctx.data_dir, a.query, ["policy"])


def search_past_cases(ctx: ToolContext, a: QueryArgs) -> Any:
    return ks.search(ctx.db, ctx.principal, ctx.data_dir, a.query, ["past_case"], k=3)


def graph_rag_search(ctx: ToolContext, a: GraphRagArgs) -> Any:
    _in_scope_customer(ctx, a.customer_id)
    from fincrime.knowledge.graphrag import graph_context

    return graph_context(ctx.db, ctx.principal, ctx.data_dir, a.customer_id, a.query)


def get_risk_score(ctx: ToolContext, a: NoArgs) -> Any:
    if not ctx.case.risk:
        return None
    out = ctx.case.risk.model_dump(exclude={"shap_base_value", "thresholds", "probability"})
    if out.get("shap_factors"):
        out["how_to_read"] = (
            "shap_factors are the model's top reasons: positive shap raises the risk score, negative lowers "
            "it. The score supports, but never replaces, the evidence."
        )
    return out


def get_case_state(ctx: ToolContext, a: NoArgs) -> Any:
    brief = ctx.case.brief()
    brief["evidence_from_agents"] = [e.model_dump() for e in ctx.case.evidence]
    return brief


@dataclass(frozen=True)
class ToolSpec:
    name: str
    func: Callable[[ToolContext, Any], Any]
    args: type[BaseModel]
    description: str
    permission: str


TOOLS: dict[str, ToolSpec] = {
    t.name: t
    for t in [
        ToolSpec(
            "get_transactions",
            get_transactions,
            TxnArgs,
            "List an account's transactions (largest first within filters, returned in time order). "
            "Pass account_ids to fetch several accounts in one call (limit applies per account). "
            "Fields include txn_id, amount_usd, channel, country, counterparty and free-text reference.",
            "transactions:read",
        ),
        ToolSpec(
            "get_account_profile",
            get_account_profile,
            AccountArgs,
            "Account details, expected monthly volume and monthly in/out totals in USD.",
            "transactions:read",
        ),
        ToolSpec(
            "run_typology_rules",
            run_typology_rules,
            AccountArgs,
            "Run the deterministic typology rules (R1-R6, X1-X3) on one account; returns hits with txn_ids.",
            "transactions:read",
        ),
        ToolSpec(
            "get_entity_graph",
            get_entity_graph,
            GraphArgs,
            "Money-flow and relationship graph around a customer "
            "(accounts, counterparties, linked customers).",
            "transactions:read",
        ),
        ToolSpec(
            "find_cycles",
            find_cycles,
            CustomerArgs,
            "Material money cycles (each hop >= 5,000 USD) that pass through the customer's accounts.",
            "transactions:read",
        ),
        ToolSpec(
            "shortest_path_to_risk",
            shortest_path_to_risk,
            CustomerArgs,
            "Shortest money paths from the customer's accounts to sanctioned, PEP, offshore, high-risk "
            "jurisdiction or crypto-exchange entities.",
            "transactions:read",
        ),
        ToolSpec(
            "get_customer_kyc",
            get_customer_kyc,
            CustomerArgs,
            "Customer profile, accounts, KYC record (source of funds, expected activity, notes) "
            "and relationships.",
            "customers:read",
        ),
        ToolSpec(
            "screen_sanctions_pep",
            screen_sanctions_pep,
            ScreenArgs,
            "Fuzzy-screen a name against sanctions and PEP lists (threshold 88).",
            "customers:read",
        ),
        ToolSpec(
            "search_adverse_media",
            search_adverse_media,
            CustomerArgs,
            "Adverse media articles linked to a customer (citations DOC-xxxxx#section).",
            "customers:read",
        ),
        ToolSpec(
            "search_regulations",
            search_regulations,
            QueryArgs,
            "Search regulation summaries and typology notes. Returns passages with citations.",
            "cases:read",
        ),
        ToolSpec(
            "search_policies",
            search_policies,
            QueryArgs,
            "Search internal AML policies and procedures. Returns passages with citations.",
            "cases:read",
        ),
        ToolSpec(
            "search_past_cases",
            search_past_cases,
            QueryArgs,
            "Search closed past cases (restricted to senior roles). Returns passages with citations.",
            "cases:read",
        ),
        ToolSpec(
            "graph_rag_search",
            graph_rag_search,
            GraphRagArgs,
            "GraphRAG: links the names and ids in your query to the customer's entity graph and returns "
            "graph facts (risk paths, cycles, largest flows, relationships, documents that mention them) "
            "with the ids to cite, plus matching typology, regulation and policy passages (DOC citations).",
            "transactions:read",
        ),
        ToolSpec(
            "get_risk_score",
            get_risk_score,
            NoArgs,
            "The case risk score (XGBoost model, 0-100), tier, model version and its top SHAP factors.",
            "cases:read",
        ),
        ToolSpec(
            "get_case_state",
            get_case_state,
            NoArgs,
            "Compact case state: deterministic findings, risk and other agents' findings and evidence.",
            "cases:read",
        ),
    ]
}

ALLOWLISTS: dict[str, list[str]] = {
    "investigator": [
        "get_transactions",
        "get_account_profile",
        "run_typology_rules",
        "get_entity_graph",
        "find_cycles",
        "shortest_path_to_risk",
        "graph_rag_search",
        "search_regulations",
    ],
    "kyc_screening": ["get_customer_kyc", "screen_sanctions_pep", "search_adverse_media"],
    "compliance_reporting": [
        "search_regulations",
        "search_policies",
        "search_past_cases",
        "graph_rag_search",
        "get_risk_score",
        "get_case_state",
    ],
    "supervisor": ["get_case_state"],
}


def idempotency_key(case_id: str, agent: str, tool: str, params: dict[str, Any]) -> str:
    raw = json.dumps([case_id, agent, tool, params], sort_keys=True, default=str)
    return hashlib.sha256(raw.encode()).hexdigest()[:32]


def call_tool(ctx: ToolContext, name: str, raw_args: dict[str, Any]) -> str:
    """Execute one tool call for an agent and return the (JSON) text the model will see."""
    started = time.perf_counter()
    spec = TOOLS.get(name)
    params = dict(raw_args or {})
    key = idempotency_key(ctx.case.case_id, ctx.agent, name, params)

    def finish(status: str, text: str, error: str | None = None, flags: list[str] | None = None) -> str:
        ctx.case.tool_calls.append(
            ToolCallRecord(
                agent=ctx.agent,
                tool=name,
                params=redact_obj(params),
                param_digests=redacted_digests(params),
                idempotency_key=key,
                status=status,
                latency_ms=round(1000 * (time.perf_counter() - started), 1),
                error=error,
                flags=flags or [],
            )
        )
        if flags:
            record(
                ctx.db,
                actor_type="system",
                actor_id="guardrails",
                on_behalf_of=ctx.principal.user_id,
                action="prompt_injection_flag",
                tool=name,
                params={"flags": flags},
                case_id=ctx.case.case_id,
                outcome="flagged",
            )
        if status != "cached":
            record(
                ctx.db,
                actor_type="agent",
                actor_id=ctx.agent,
                on_behalf_of=ctx.principal.user_id,
                action="tool_call",
                tool=name,
                params=params,
                case_id=ctx.case.case_id,
                outcome="success" if status == "success" else status if status == "denied" else "error",
                model=ctx.model,
                prompt_version=ctx.prompt_version,
            )
        return text

    if key in ctx.cache:
        cached = ctx.cache[key]
        flags = ["possible_prompt_injection"] if '"possible_prompt_injection"' in cached[:40] else []
        return finish("cached", cached, flags=flags)
    if spec is None or name not in ALLOWLISTS.get(ctx.agent, []):
        return finish(
            "denied",
            json.dumps({"error": f"tool '{name}' is not allowed for {ctx.agent}"}),
            "not on allowlist",
        )
    used = sum(
        1 for t in ctx.case.tool_calls[ctx.first_call :] if t.agent == ctx.agent and t.status != "cached"
    )
    if used >= ctx.max_tool_calls:
        return finish(
            "error",
            json.dumps({"error": "tool budget for this agent is used up; submit findings now"}),
            "budget exceeded",
        )
    try:
        policy.require(ctx.principal, spec.permission)
        args = spec.args.model_validate(params)
        result = spec.func(ctx, args)
    except (policy.PermissionDenied, ToolDenied) as e:
        return finish("denied", json.dumps({"error": f"not permitted: {e}"}), str(e))
    except Exception as e:  # validation or service error: report to the model, do not crash the case
        return finish("error", json.dumps({"error": f"{type(e).__name__}: {str(e)[:300]}"}), str(e)[:300])
    hits = injection.scan(result)
    flags: list[str] = []
    if hits:
        result = injection.wrap(result, hits)
        flags = sorted({f"possible_prompt_injection:{p}" for h in hits for p in h["patterns"]})
    text = json.dumps(result, default=str)
    if len(text) > MAX_RESULT_CHARS:
        text = text[:MAX_RESULT_CHARS] + ' ... [truncated: narrow the query]"'
    ctx.cache[key] = text
    return finish("success", text, flags=flags)
