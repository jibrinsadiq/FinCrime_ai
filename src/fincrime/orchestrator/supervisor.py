"""Agent 1, the Supervisor: deterministic triage, LLM routing and the fallback routing table.

The Supervisor only routes. It reads the case brief and the findings so far and answers through one
forced tool call, `route_to_agent`, validated against a strict schema. An invalid answer gets one
retry with the errors; after that, or if the model is unavailable, the deterministic routing table
decides (docs/03_agent_architecture.md §3.3).
"""

from __future__ import annotations

import json
from collections import Counter
from typing import Any, Literal

from langchain_core.language_models.chat_models import BaseChatModel
from langchain_core.messages import AIMessage, BaseMessage, HumanMessage, SystemMessage, ToolMessage
from langchain_core.tools import StructuredTool
from pydantic import BaseModel, Field, ValidationError

from fincrime.agents.runner import load_prompt
from fincrime.case.state import InvestigationCase, RoutingDecision

SPECIALISTS = ("investigator", "kyc_screening")
ROUTE_TOOL = "route_to_agent"
MAX_RUNS_PER_SPECIALIST = 2
# Occupations with low declared income: business-like volumes on these profiles are a KYC question.
LOW_INCOME_OCCUPATIONS = ("student", "unemployed", "retired", "homemaker", "carer")


def kyc_reasons(case: InvestigationCase, subjects: list[dict[str, Any]] | None = None) -> list[str]:
    """Deterministic signals that call for KYC & Screening (shared by the table and the prompt)."""
    d = case.deterministic
    why = []
    if d.screening_hits:
        why.append("screening hits")
    if any(s.get("is_pep") for s in subjects or []):
        why.append("PEP subject")
    if any(h.rule_id.startswith("R6") for h in d.rule_hits):
        why.append("fan-in/fan-out rule hit")
    if len(case.subject_customer_ids) >= 3:
        why.append(f"{len(case.subject_customer_ids)} related subjects")
    if any(h.rule_id.startswith("R5") for h in d.rule_hits) and any(
        any(w in (s.get("occupation") or "").lower() for w in LOW_INCOME_OCCUPATIONS) for s in subjects or []
    ):
        why.append("profile deviation on a low-income profile")
    return why


class RouteToAgent(BaseModel):
    next: list[Literal["investigator", "kyc_screening", "FINISH"]] = Field(
        min_length=1,
        max_length=2,
        description="Specialists to run next (in parallel), or ['FINISH'] to hand over to Compliance",
    )
    reason: str = Field(max_length=600, description="One or two sentences: why this routing")
    investigator_request: str | None = Field(
        default=None, max_length=500, description="Follow-up question for the investigator (later rounds)"
    )
    kyc_request: str | None = Field(
        default=None, max_length=500, description="Follow-up question for KYC & Screening (later rounds)"
    )


class Route(BaseModel):
    """What the graph needs from a routing step."""

    decision: RoutingDecision
    requests: dict[str, str] = {}
    tokens: tuple[int, int] = (0, 0)
    error: str | None = None  # why the LLM route was not used, if it was not

    @property
    def agents(self) -> list[str]:
        return [a for a in self.decision.next if a in SPECIALISTS]


# ----------------------------------------------------------------------------- triage (deterministic)
def triage(case: InvestigationCase) -> RoutingDecision | None:
    """Skip the specialists when there is nothing to investigate: no rule, screening or graph
    signal and a low risk score. Returns None when the Supervisor should decide."""
    d = case.deterministic
    signals = (
        d.rule_hits
        or d.screening_hits
        or any(g.cycles or g.risk_paths for g in d.graph)
        or (case.risk and case.risk.tier != "low")
    )
    if signals:
        return None
    return RoutingDecision(
        next=["FINISH"],
        reason="Triage: low risk score and no rule, screening or network signals; likely false positive.",
        source="triage",
    )


# ----------------------------------------------------------------------------- routing table (fallback)
def routing_table(
    case: InvestigationCase,
    round_: int,
    runs: Counter[str],
    subjects: list[dict[str, Any]] | None = None,
) -> RoutingDecision:
    """Deterministic fallback route. Round 1: the investigator always (every alert is about money
    movement); KYC & Screening when `kyc_reasons` finds a signal. Later rounds: FINISH."""
    if round_ > 0:
        return RoutingDecision(
            next=["FINISH"], reason="Routing table: specialists have reported.", source="fallback_table"
        )
    why = kyc_reasons(case, subjects)
    nxt = ["investigator"] + (["kyc_screening"] if why else [])
    nxt = [a for a in nxt if runs[a] < MAX_RUNS_PER_SPECIALIST] or ["FINISH"]
    reason = "Routing table: money movement to the investigator" + (
        f"; KYC & Screening for {', '.join(why)}." if why else "."
    )
    return RoutingDecision(next=nxt, reason=reason, source="fallback_table")


# ----------------------------------------------------------------------------- LLM routing
def _route_tool() -> StructuredTool:
    return StructuredTool.from_function(
        func=lambda **_: "",
        name=ROUTE_TOOL,
        args_schema=RouteToAgent,
        description="Choose which specialists run next, or FINISH.",
    )


def check(route: RouteToAgent, runs: Counter[str]) -> list[str]:
    errors = []
    if "FINISH" in route.next and len(route.next) > 1:
        errors.append("FINISH must be the only entry in 'next'")
    if len(set(route.next)) != len(route.next):
        errors.append("'next' has duplicates")
    for a in route.next:
        if a in SPECIALISTS and runs[a] >= MAX_RUNS_PER_SPECIALIST:
            errors.append(f"{a} has already run {runs[a]} times; choose FINISH or the other specialist")
    return errors


def supervisor_view(
    case: InvestigationCase, subjects: list[dict[str, Any]], round_: int, runs: Counter[str]
) -> str:
    brief = case.brief()
    brief["subjects"] = subjects
    brief["kyc_signals"] = kyc_reasons(case, subjects)
    brief["round"] = round_ + 1
    brief["specialist_runs"] = dict(runs)
    brief["incomplete_sections"] = [k for k, f in case.findings.items() if not f.complete]
    brief["budget_used"] = case.budget.model_dump()
    return (
        f"Decide the next step for case {case.case_id} (round {round_ + 1}).\n"
        f"<case_data>\n{json.dumps(brief, indent=1, default=str)}\n</case_data>"
    )


def llm_route(
    case: InvestigationCase,
    llm: BaseChatModel,
    subjects: list[dict[str, Any]],
    round_: int,
    runs: Counter[str],
) -> Route:
    system, version = load_prompt("supervisor")
    model = llm.bind_tools([_route_tool()], tool_choice=ROUTE_TOOL)
    messages: list[BaseMessage] = [
        SystemMessage(content=system),
        HumanMessage(content=supervisor_view(case, subjects, round_, runs)),
    ]
    tin = tout = 0
    errors: list[str] = []
    for _attempt in range(2):  # first answer + one retry with the validation errors
        try:
            resp = model.invoke(messages)
        except Exception as e:  # provider error after the client's retries (and fallback model)
            return Route(
                decision=routing_table(case, round_, runs, subjects),
                tokens=(tin, tout),
                error=f"supervisor LLM failed: {type(e).__name__}: {str(e)[:200]}",
            )
        usage = getattr(resp, "usage_metadata", None) or {}
        tin += usage.get("input_tokens", 0)
        tout += usage.get("output_tokens", 0)
        call = next((c for c in getattr(resp, "tool_calls", []) or [] if c["name"] == ROUTE_TOOL), None)
        if call is None:
            errors = [f"answer by calling {ROUTE_TOOL}"]
        else:
            try:
                route = RouteToAgent.model_validate(call["args"])
                errors = check(route, runs)
            except ValidationError as e:
                errors = [f"{'.'.join(map(str, er['loc']))}: {er['msg']}" for er in e.errors()[:6]]
            if not errors:
                requests = {
                    k: v
                    for k, v in {
                        "investigator": route.investigator_request,
                        "kyc_screening": route.kyc_request,
                    }.items()
                    if v and k in route.next
                }
                return Route(
                    decision=RoutingDecision(
                        next=list(route.next),
                        reason=f"[{version}] {route.reason}",
                        source="llm",
                        round=round_,
                    ),
                    requests=requests,
                    tokens=(tin, tout),
                )
        messages.append(resp if isinstance(resp, AIMessage) else AIMessage(content=str(resp)))
        if call is not None:
            messages.append(
                ToolMessage(
                    content=json.dumps({"accepted": False, "errors": errors}), tool_call_id=call["id"]
                )
            )
        else:
            messages.append(HumanMessage(content=f"Invalid answer: {errors}. Call {ROUTE_TOOL} now."))
    fallback = routing_table(case, round_, runs, subjects)
    fallback.round = round_
    return Route(decision=fallback, tokens=(tin, tout), error=f"invalid supervisor output: {errors}")
