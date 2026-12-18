"""A bounded tool-calling agent built as a small LangGraph graph (decision D15).

    agent ──tool calls──► tools ──► agent ... ──submit_findings (valid)──► END
      │ no tool call                 │ invalid submission → errors returned, repair (max 2)
      └► nudge (once) ──► agent      └ step / time budget reached → finalize ──► tools
                                       (one last turn where only submit_findings is offered)

The agent can only call the tools on its allowlist plus `submit_findings`. Failures never crash
the case: they are recorded and the agent's section is marked incomplete.
"""

from __future__ import annotations

import json
import time
from datetime import timedelta
from typing import Annotated, Any, TypedDict

from langchain_core.language_models.chat_models import BaseChatModel
from langchain_core.messages import AIMessage, BaseMessage, HumanMessage, SystemMessage, ToolMessage
from langchain_core.tools import StructuredTool
from langgraph.graph import END, START, StateGraph
from langgraph.graph.message import add_messages
from pydantic import ValidationError
from sqlalchemy import select

from fincrime.agents.schemas import SUBMISSION_SCHEMAS, validate
from fincrime.audit.log import record
from fincrime.case.state import AgentFinding, ErrorRecord, EvidenceItem
from fincrime.config import PROJECT_ROOT, get_settings
from fincrime.db.models import Counterparty, Transaction
from fincrime.tools.registry import ALLOWLISTS, TOOLS, ToolContext, call_tool

PROMPT_DIR = PROJECT_ROOT / "prompts"
SUBMIT = "submit_findings"


def load_prompt(agent: str) -> tuple[str, str]:
    shared = (PROMPT_DIR / "_shared.md").read_text(encoding="utf-8")
    text = (PROMPT_DIR / f"{agent}.md").read_text(encoding="utf-8")
    first = text.splitlines()[0]
    version = first.split("version:")[1].strip(" ->") if "version:" in first else "unversioned"
    return f"{text}\n\n{shared}", f"{agent}@{version}"


class AgentState(TypedDict):
    messages: Annotated[list[BaseMessage], add_messages]
    submission: dict[str, Any] | None
    steps: int
    repairs: int
    nudges: int
    error: str | None
    finalized: bool
    last_errors: list[str]


def _submit_tool(agent: str) -> StructuredTool:
    return StructuredTool.from_function(
        func=lambda **_: "",
        name=SUBMIT,
        args_schema=SUBMISSION_SCHEMAS[agent],
        description="Submit your final findings. Call exactly once, when your investigation is complete.",
    )


def _lc_tools(agent: str) -> list[StructuredTool]:
    tools = [
        StructuredTool.from_function(
            func=lambda **_: "", name=s.name, description=s.description, args_schema=s.args
        )
        for s in (TOOLS[n] for n in ALLOWLISTS[agent])
    ]
    tools.append(_submit_tool(agent))
    return tools


MAX_LINKED_COUNTERPARTIES = 15
MAX_LINKED_LEGS = 15


def other_leg(db: Any, t: Transaction, scope_accounts: set[str]) -> str | None:
    """The matching leg of an internal transfer: same amount, opposite direction, on the account the
    counterparty stands for, booked within an hour, and inside the case."""
    cpt = db.get(Counterparty, t.counterparty_id)
    if cpt is None or not cpt.is_internal or cpt.linked_account_id not in scope_accounts:
        return None
    mirror = db.scalars(
        select(Counterparty.counterparty_id).where(
            Counterparty.is_internal.is_(True), Counterparty.linked_account_id == t.account_id
        )
    ).first()
    if mirror is None:
        return None
    window = timedelta(hours=1)
    leg = db.scalars(
        select(Transaction.txn_id).where(
            Transaction.account_id == cpt.linked_account_id,
            Transaction.counterparty_id == mirror,
            Transaction.direction == ("in" if t.direction == "out" else "out"),
            Transaction.amount_usd == t.amount_usd,
            Transaction.timestamp.between(t.timestamp - window, t.timestamp + window),
        )
    ).first()
    return leg


def with_linked_evidence(
    db: Any, evidence: list[EvidenceItem], scope_accounts: set[str] | None = None
) -> list[EvidenceItem]:
    """Attach facts that follow from a cited transaction (Day 7 eval fixes, D20/D21).

    - its counterparty (the second live eval found counterparty ids left out even when the
      transaction itself was cited);
    - for an internal transfer between two accounts of the case, the other leg (the third live eval
      found 24 transfers cited from one account only).
    The links are facts in the data, so they are added deterministically and marked as such in the
    note; the agent's own items are kept unchanged and first."""
    have = {e.ref for e in evidence}
    cpts: list[EvidenceItem] = []
    legs: list[EvidenceItem] = []
    for e in evidence:
        if not e.ref.startswith("TXN-"):
            continue
        t = db.get(Transaction, e.ref)
        if t is None:
            continue
        if len(cpts) < MAX_LINKED_COUNTERPARTIES and t.counterparty_id not in have:
            have.add(t.counterparty_id)
            cpts.append(
                EvidenceItem(
                    ref=t.counterparty_id,
                    kind="counterparty",
                    note=f"Counterparty of {e.ref} (linked automatically)",
                    source_agent=e.source_agent,
                )
            )
        if scope_accounts and len(legs) < MAX_LINKED_LEGS:
            leg = other_leg(db, t, scope_accounts)
            if leg and leg not in have:
                have.add(leg)
                legs.append(
                    EvidenceItem(
                        ref=leg,
                        kind="transaction",
                        note=f"Other leg of internal transfer {e.ref} (linked automatically)",
                        source_agent=e.source_agent,
                    )
                )
    return evidence + cpts + legs


def run_agent(
    agent: str,
    ctx: ToolContext,
    llm: BaseChatModel,
    model_name: str | None = None,
    *,
    instructions: str | None = None,
    fallback: BaseChatModel | None = None,
    fallback_name: str | None = None,
) -> AgentFinding:
    """Run one specialist on the case.

    `instructions` is an extra request from the Supervisor (a follow-up question) or from the
    validator (issues to fix). `fallback` is a secondary model used for a turn when the primary
    model still fails after the client's own retries (Day 4, decision D16).
    """
    settings = get_settings()
    case = ctx.case
    system, prompt_version = load_prompt(agent)
    ctx.prompt_version, ctx.model = prompt_version, model_name
    bound = llm.bind_tools(_lc_tools(agent))
    # Used for the final turn when the budget runs out: the model may only submit.
    submit_only = llm.bind_tools([_submit_tool(agent)], tool_choice=SUBMIT)
    fb_bound = fallback.bind_tools(_lc_tools(agent)) if fallback is not None else None
    fb_submit_only = (
        fallback.bind_tools([_submit_tool(agent)], tool_choice=SUBMIT) if fallback is not None else None
    )
    used_fallback = False
    schema = SUBMISSION_SCHEMAS[agent]
    scale = max(1.0, ctx.max_tool_calls / settings.agent_max_steps)  # bigger cases get more budget
    deadline = time.monotonic() + settings.agent_timeout_seconds * scale
    max_steps = ctx.max_tool_calls + 3  # tool steps plus room to submit and repair
    seen: list[str] = [
        json.dumps(case.brief(), default=str),
        json.dumps([e.model_dump() for e in case.evidence], default=str),
    ]

    def agent_node(state: AgentState) -> dict[str, Any]:
        nonlocal used_fallback
        model = submit_only if state["finalized"] else bound
        try:
            resp = model.invoke(state["messages"])
        except Exception as e:  # provider error after the client's own retries
            failure = f"LLM call failed: {type(e).__name__}: {str(e)[:200]}"
            if fb_bound is None:
                return {"error": failure, "steps": state["steps"] + 1}
            try:
                resp = (fb_submit_only if state["finalized"] else fb_bound).invoke(state["messages"])
            except Exception as e2:
                return {
                    "error": f"{failure}; fallback model also failed: {type(e2).__name__}: {str(e2)[:200]}",
                    "steps": state["steps"] + 1,
                }
            if not used_fallback:
                used_fallback = True
                case.errors.append(
                    ErrorRecord(where=agent, message=f"{failure}; switched to fallback model {fallback_name}")
                )
        usage = getattr(resp, "usage_metadata", None) or {}
        case.budget.input_tokens += usage.get("input_tokens", 0)
        case.budget.output_tokens += usage.get("output_tokens", 0)
        case.budget.steps += 1
        return {"messages": [resp], "steps": state["steps"] + 1}

    def tools_node(state: AgentState) -> dict[str, Any]:
        last = state["messages"][-1]
        out: list[BaseMessage] = []
        submission, repairs, last_errors = None, state["repairs"], state["last_errors"]
        for tc in last.tool_calls:
            if tc["name"] == SUBMIT:
                try:
                    sub = schema.model_validate(tc["args"])
                    errors = validate(ctx.db, ctx.principal, sub, "\n".join(seen), scope=ctx.scope_customers)
                except ValidationError as e:
                    errors = [f"{'.'.join(map(str, err['loc']))}: {err['msg']}" for err in e.errors()[:8]]
                if errors:
                    repairs += 1
                    last_errors = errors
                    out.append(
                        ToolMessage(
                            content=json.dumps({"accepted": False, "errors": errors}), tool_call_id=tc["id"]
                        )
                    )
                else:
                    submission = sub.model_dump()
                    out.append(ToolMessage(content=json.dumps({"accepted": True}), tool_call_id=tc["id"]))
            elif state["finalized"]:
                out.append(
                    ToolMessage(
                        content=json.dumps({"error": f"budget used up; only {SUBMIT} is allowed now"}),
                        tool_call_id=tc["id"],
                    )
                )
            else:
                text = call_tool(ctx, tc["name"], tc["args"])
                seen.append(text)
                case.budget.tool_calls += 1
                out.append(ToolMessage(content=text, tool_call_id=tc["id"]))
        return {"messages": out, "submission": submission, "repairs": repairs, "last_errors": last_errors}

    def finalize_node(state: AgentState) -> dict[str, Any]:
        return {
            "messages": [
                HumanMessage(
                    content=(
                        f"Your step/time budget is used up. Call {SUBMIT} now with the findings you have, "
                        "citing only ids you have already seen. Lower your confidence if the work is partial."
                    )
                )
            ],
            "finalized": True,
        }

    def nudge_node(state: AgentState) -> dict[str, Any]:
        return {
            "messages": [HumanMessage(content=f"Call {SUBMIT} now with your findings.")],
            "nudges": state["nudges"] + 1,
        }

    def after_agent(state: AgentState) -> str:
        if state["error"]:
            return END
        last = state["messages"][-1]
        if isinstance(last, AIMessage) and last.tool_calls:
            return "tools"
        if state["finalized"]:
            return END
        return "nudge" if state["nudges"] < 1 else "finalize"

    def after_tools(state: AgentState) -> str:
        if state["submission"] or state["repairs"] > 2:
            return END
        if state["steps"] >= max_steps or time.monotonic() > deadline:
            # One forced submit turn, plus one repair of it if needed.
            if not state["finalized"]:
                return "finalize"
            if state["steps"] >= max_steps + 2:
                return END
        return "agent"

    g = StateGraph(AgentState)
    g.add_node("agent", agent_node)
    g.add_node("tools", tools_node)
    g.add_node("nudge", nudge_node)
    g.add_node("finalize", finalize_node)
    g.add_edge(START, "agent")
    g.add_conditional_edges("agent", after_agent, ["tools", "nudge", "finalize", END])
    g.add_conditional_edges("tools", after_tools, ["agent", "finalize", END])
    g.add_edge("nudge", "agent")
    g.add_edge("finalize", "agent")
    graph = g.compile()

    task = (
        f"Investigate case {case.case_id}. Case data (from deterministic pre-processing, trusted):\n"
        f"<case_data>\n{json.dumps(case.brief(), indent=1, default=str)}\n</case_data>"
    )
    if instructions:
        seen.append(instructions)
        task += (
            "\nRequest for this run (from the supervisor or validator):\n"
            f"<request>\n{instructions}\n</request>"
        )
    if case.evidence:
        task += (
            "\nEvidence already gathered by other agents:\n<evidence>\n"
            + json.dumps([e.model_dump() for e in case.evidence], default=str)
            + "\n</evidence>"
        )
    started = time.monotonic()
    state = graph.invoke(
        {
            "messages": [SystemMessage(content=system), HumanMessage(content=task)],
            "submission": None,
            "steps": 0,
            "repairs": 0,
            "nudges": 0,
            "error": None,
            "finalized": False,
            "last_errors": [],
        },
        {"recursion_limit": 4 * max_steps + 10},
    )
    case.budget.elapsed_s += round(time.monotonic() - started, 2)

    sub = state["submission"]
    if sub is None:
        reason = state["error"] or (
            "invalid submission after repairs"
            if state["repairs"] > 2
            else "no findings submitted within the step/time budget"
        )
        if state["last_errors"]:
            reason += "; last validation errors: " + " | ".join(state["last_errors"][:5])
        case.errors.append(ErrorRecord(where=agent, message=reason))
        finding = AgentFinding(
            agent=agent,
            summary=f"Incomplete: {reason}",
            complete=False,
            error=reason,
            confidence=0,
            prompt_version=prompt_version,
            model=model_name,
        )
    else:
        finding = AgentFinding(
            agent=agent,
            summary=sub["summary"],
            typologies=sub["typologies"],
            risk_signals=sub["risk_signals"],
            evidence=with_linked_evidence(
                ctx.db,
                [EvidenceItem(**e, source_agent=agent) for e in sub["evidence"]],
                ctx.scope_accounts(),
            ),
            confidence=sub["confidence"],
            primary_typology=sub.get("primary_typology"),
            recommendation=sub.get("recommendation"),
            narrative=sub.get("narrative"),
            prompt_version=prompt_version,
            model=f"{model_name} (+fallback {fallback_name})" if used_fallback else model_name,
        )
        case.evidence.extend(finding.evidence)
    case.findings[agent] = finding
    record(
        ctx.db,
        actor_type="agent",
        actor_id=agent,
        on_behalf_of=ctx.principal.user_id,
        action="agent_finished",
        case_id=case.case_id,
        outcome="success" if finding.complete else "error",
        params={"typologies": finding.typologies, "complete": finding.complete},
        model=model_name,
        prompt_version=prompt_version,
    )
    return finding


__all__ = ["run_agent", "load_prompt"]
