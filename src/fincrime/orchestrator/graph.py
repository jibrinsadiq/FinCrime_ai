"""The case workflow: a LangGraph state graph with the Supervisor and the three specialists.

    preprocess ─► triage ─┬─────────────────────────────► compliance_reporting ─► validate
                          └► supervisor ─┬► investigator ──┐        ▲  (one repair) │
                               ▲         └► kyc_screening ─┤        └──────────────┤
                               └───────────────────────────┘                       │
                    supervisor ─FINISH─► compliance_reporting      prepare_approval ◄┤
                                                                   human_approval    └► dead_letter
                                                                   (interrupt: review)
               reopen ◄─more_info─ human_approval ─draft_sar approved─► prepare_mlro
        (specialists answer the reviewer, once)  │          mlro_approval (interrupt: four-eyes check)
                                                 └──────► finalise ◄──────┘

- The Supervisor picks the specialists; when it picks both they run in parallel and join.
- Graph state holds plain JSON so every step can be checkpointed (SQLite) and resumed.
- List and dict fields use reducers, so parallel agents append to the shared case instead of
  overwriting each other.
- Guards: supervisor steps, specialist rounds, runs per specialist, case token and time budgets.
- Human approval (Day 7): role-checked decisions (approval.py), four-eyes on SAR drafts, one
  `more_info` loop-back.
- Failures: node retries for transient errors, a secondary model for agents, the routing table for
  the Supervisor, and a dead-letter queue when a case cannot be finished.
"""

from __future__ import annotations

import sqlite3
import time
from collections import Counter
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import UTC, datetime
from functools import lru_cache
from pathlib import Path
from typing import Annotated, Any, TypedDict

from langchain_core.language_models.chat_models import BaseChatModel
from langgraph.checkpoint.sqlite import SqliteSaver
from langgraph.graph import END, START, StateGraph
from langgraph.runtime import Runtime
from langgraph.types import Command, RetryPolicy, interrupt
from sqlalchemy.exc import OperationalError
from sqlalchemy.orm import Session

from fincrime.agents.runner import run_agent
from fincrime.agents.specialists import save
from fincrime.audit.log import record
from fincrime.auth import policy
from fincrime.auth.tokens import Principal
from fincrime.case.state import (
    AgentFinding,
    BudgetUsage,
    ErrorRecord,
    HumanDecision,
    InvestigationCase,
    RoutingDecision,
    ValidationResult,
)
from fincrime.config import get_settings
from fincrime.db.models import Base, DeadLetter
from fincrime.db.session import session_scope
from fincrime.guardrails.output import check_report
from fincrime.guardrails.pii import redact
from fincrime.orchestrator import supervisor as sup
from fincrime.services import access
from fincrime.services.preprocess import preprocess
from fincrime.tools.registry import ToolContext


# ----------------------------------------------------------------------------- runtime context
@dataclass
class OrchestratorContext:
    """Per-run dependencies. Not checkpointed: pass them again when resuming."""

    principal: Principal
    llm_for: Callable[[str], BaseChatModel]  # agent name ("supervisor" too) -> primary chat model
    fallback_for: Callable[[str], BaseChatModel | None] | None = None
    model_name: str | None = None
    fallback_name: str | None = None
    db_url: str | None = None


@contextmanager
def _session(ctx: OrchestratorContext) -> Iterator[Session]:
    # One session per node: parallel specialists run in separate threads.
    yield from session_scope(ctx.db_url or get_settings().db_url())


# ----------------------------------------------------------------------------- graph state
def _merge(a: dict | None, b: dict | None) -> dict:
    return {**(a or {}), **(b or {})}


def _concat(a: list | None, b: list | None) -> list:
    return (a or []) + (b or [])


def _count(a: dict | None, b: dict | None) -> dict:
    out = dict(a or {})
    for k, v in (b or {}).items():
        out[k] = out.get(k, 0) + v
    return out


def _add_budget(a: dict | None, b: dict | None) -> dict:
    out = BudgetUsage().model_dump()
    for d in (a or {}, b or {}):
        for k, v in d.items():
            out[k] = round(out.get(k, 0) + v, 2)
    return out


class CaseGraphState(TypedDict, total=False):
    case_id: str
    base: dict  # InvestigationCase JSON from preprocess (deterministic findings, risk, scope)
    status: str
    findings: Annotated[dict, _merge]  # agent -> AgentFinding JSON
    evidence: Annotated[list, _concat]
    tool_calls: Annotated[list, _concat]
    errors: Annotated[list, _concat]
    plan: Annotated[list, _concat]  # RoutingDecision JSON
    budget: Annotated[dict, _add_budget]
    tool_cache: Annotated[dict, _merge]  # idempotency key -> tool result text
    runs: Annotated[dict, _count]  # specialist -> times run
    pending: list[str]  # specialists chosen by the last supervisor step
    requests: dict  # specialist -> follow-up question from the supervisor
    round: int
    supervisor_steps: int
    validation: dict | None
    repairs: int
    next_node: str
    human_decision: dict | None
    approvals: Annotated[list, _concat]  # HumanDecision JSON, every pause answered (Day 7)
    more_info_used: int


def to_case(s: CaseGraphState) -> InvestigationCase:
    data = dict(s["base"])
    seen, evidence = set(), []
    for e in s.get("evidence", []):
        key = (e["ref"], e.get("source_agent"))
        if key not in seen:
            seen.add(key)
            evidence.append(e)
    data.update(
        status=s.get("status") or data.get("status", "in_analysis"),
        findings=s.get("findings", {}),
        evidence=evidence,
        tool_calls=s.get("tool_calls", []),
        errors=s.get("errors", []),
        plan=s.get("plan", []),
        budget=s.get("budget") or {},
        validation=s.get("validation"),
        human_decision=s.get("human_decision"),
        approvals=s.get("approvals", []),
    )
    return InvestigationCase.model_validate(data)


def _dump(items: list) -> list[dict]:
    return [i.model_dump(mode="json") for i in items]


def _err(where: str, message: str) -> dict:
    return ErrorRecord(where=where, message=message).model_dump(mode="json")


# ----------------------------------------------------------------------------- nodes
def preprocess_node(state: CaseGraphState, runtime: Runtime[OrchestratorContext]) -> dict:
    ctx = runtime.context
    with _session(ctx) as db:
        case = preprocess(db, ctx.principal, state["case_id"])
        record(
            db,
            actor_type="user",
            actor_id=ctx.principal.user_id,
            action="investigation_started",
            case_id=case.case_id,
            outcome="success",
            params={"orchestrator": "supervisor-graph", "model": ctx.model_name},
        )
        save(db, case)
    return {
        "base": case.model_dump(mode="json"),
        "status": "in_analysis",
        "pending": [],
        "requests": {},
        "round": 0,
        "supervisor_steps": 0,
        "repairs": 0,
        "validation": None,
        "human_decision": None,
        "more_info_used": 0,
    }


def triage_node(state: CaseGraphState, runtime: Runtime[OrchestratorContext]) -> dict:
    decision = sup.triage(to_case(state))
    return {"plan": _dump([decision])} if decision else {}


def after_triage(state: CaseGraphState) -> str:
    plan = state.get("plan") or []
    return "compliance_reporting" if plan and plan[-1]["source"] == "triage" else "supervisor"


def _subjects(db: Session, p: Principal, case: InvestigationCase) -> list[dict[str, Any]]:
    out = []
    for cid in case.subject_customer_ids:
        c = access.customer(db, p, cid)
        out.append(
            {
                "customer_id": cid,
                "type": c.customer_type,
                "occupation": c.occupation,
                "segment": c.segment,
                "risk_rating": c.risk_rating,
                "onboarded": str(c.onboarding_date),
                "is_pep": c.is_pep,
            }
        )
    return out


def supervisor_node(state: CaseGraphState, runtime: Runtime[OrchestratorContext]) -> dict:
    ctx = runtime.context
    settings = get_settings()
    case = to_case(state)
    round_, steps = state.get("round", 0), state.get("supervisor_steps", 0)
    runs = Counter(state.get("runs", {}))
    tokens = case.budget.input_tokens + case.budget.output_tokens
    out: dict[str, Any] = {"supervisor_steps": steps + 1}

    guard = None
    if steps >= settings.supervisor_max_steps:
        guard = f"supervisor step limit ({settings.supervisor_max_steps}) reached"
    elif round_ >= settings.supervisor_max_rounds:
        guard = f"specialist round limit ({settings.supervisor_max_rounds}) reached"
    elif tokens >= settings.case_token_budget:
        guard = f"case token budget used ({tokens:,} of {settings.case_token_budget:,})"
    elif case.budget.elapsed_s >= settings.case_timeout_seconds:
        guard = (
            f"case time budget used ({case.budget.elapsed_s:.0f}s of {settings.case_timeout_seconds:.0f}s)"
        )

    started = time.monotonic()
    if guard:
        decision = RoutingDecision(next=["FINISH"], reason=f"Guard: {guard}.", source="guard")
        requests: dict[str, str] = {}
        if round_ == 0 or "limit" not in guard:
            out["errors"] = [_err("supervisor", guard)]
    else:
        with _session(ctx) as db:
            subjects = _subjects(db, ctx.principal, case)
        route = sup.llm_route(case, ctx.llm_for("supervisor"), subjects, round_, runs)
        tin, tout = route.tokens
        fb = ctx.fallback_for("supervisor") if ctx.fallback_for else None
        if route.error and route.error.startswith("supervisor LLM failed") and fb is not None:
            second = sup.llm_route(case, fb, subjects, round_, runs)
            tin, tout = tin + second.tokens[0], tout + second.tokens[1]
            if second.error:
                route.error += f"; fallback model: {second.error}"
            else:
                out["errors"] = [_err("supervisor", f"{route.error}; switched to {ctx.fallback_name}")]
                route = second
        if route.error:
            out["errors"] = [_err("supervisor", f"{route.error}; used the routing table")]
        decision, requests = route.decision, route.requests
        out["budget"] = {"steps": 1, "input_tokens": tin, "output_tokens": tout}
    decision.round = round_
    out["budget"] = _add_budget(out.get("budget"), {"elapsed_s": round(time.monotonic() - started, 2)})
    agents = [a for a in decision.next if a in sup.SPECIALISTS]
    out.update(
        plan=_dump([decision]),
        pending=agents,
        requests=requests,
        round=round_ + 1 if agents else round_,
    )
    with _session(ctx) as db:
        record(
            db,
            actor_type="agent",
            actor_id="supervisor",
            on_behalf_of=ctx.principal.user_id,
            action="route",
            case_id=case.case_id,
            outcome="success",
            params={"next": decision.next, "source": decision.source, "round": round_ + 1},
            model=ctx.model_name if decision.source == "llm" else None,
        )
    return out


def after_supervisor(state: CaseGraphState) -> list[str] | str:
    return list(state.get("pending") or []) or "compliance_reporting"


def tool_budget(case: InvestigationCase) -> int:
    """Tool calls per specialist run: the base budget plus 2 per extra account, capped at twice the base.
    The Day 7 live eval ran out of budget on 8-account mule and layering cases."""
    base = get_settings().agent_max_steps
    return min(2 * base, base + 2 * max(0, len(case.account_ids) - 1))


def _run_specialist(
    agent: str, state: CaseGraphState, ctx: OrchestratorContext, instructions: str | None
) -> dict:
    case = to_case(state)
    previous = case.findings.get(agent)
    n_calls, n_ev, n_err = len(case.tool_calls), len(case.evidence), len(case.errors)
    b0 = case.budget.model_copy()
    cache = {k: v for k, v in (state.get("tool_cache") or {}).items()}
    fallback = ctx.fallback_for(agent) if ctx.fallback_for else None
    with _session(ctx) as db:
        tctx = ToolContext(
            db=db,
            principal=ctx.principal,
            case=case,
            agent=agent,
            cache=cache,
            max_tool_calls=tool_budget(case),
        )
        finding = run_agent(
            agent,
            tctx,
            ctx.llm_for(agent),
            ctx.model_name,
            instructions=instructions,
            fallback=fallback,
            fallback_name=ctx.fallback_name,
        )
    b1 = case.budget
    out: dict[str, Any] = {
        "tool_calls": _dump(case.tool_calls[n_calls:]),
        "evidence": _dump(case.evidence[n_ev:]),
        "errors": _dump(case.errors[n_err:]),
        "budget": {k: round(getattr(b1, k) - getattr(b0, k), 2) for k in BudgetUsage.model_fields},
        "tool_cache": {k: v for k, v in tctx.cache.items() if k not in (state.get("tool_cache") or {})},
        "runs": {agent: 1},
    }
    if not finding.complete and previous is not None and previous.complete:
        out["errors"].append(_err(agent, "follow-up run incomplete; kept the earlier findings"))
    else:
        out["findings"] = {agent: finding.model_dump(mode="json")}
    return out


def _specialist_node(agent: str) -> Callable[[CaseGraphState, Runtime[OrchestratorContext]], dict]:
    def node(state: CaseGraphState, runtime: Runtime[OrchestratorContext]) -> dict:
        return _run_specialist(agent, state, runtime.context, (state.get("requests") or {}).get(agent))

    node.__name__ = f"{agent}_node"
    return node


def compliance_node(state: CaseGraphState, runtime: Runtime[OrchestratorContext]) -> dict:
    instructions = None
    v = state.get("validation")
    if v and not v["passed"]:
        instructions = "The validator rejected your previous report. Fix these issues:\n- " + "\n- ".join(
            v["issues"]
        )
    return _run_specialist("compliance_reporting", state, runtime.context, instructions)


def validate(case: InvestigationCase) -> ValidationResult:
    """Deterministic business checks on the final report. The Day 7 guardrail checks (tipping-off,
    data leaks, prompt injection) are added in `validate_node` because they need the database."""
    issues, warnings = [], []
    comp: AgentFinding | None = case.findings.get("compliance_reporting")
    if comp is None or not comp.complete:
        issues.append(
            "Compliance & Reporting did not produce a complete report"
            + (f": {comp.error}" if comp and comp.error else "")
        )
    else:
        if not comp.recommendation or not comp.narrative:
            issues.append("the report needs a recommendation and a 5W+H narrative")
        strong_sanctions = [
            h for h in case.deterministic.screening_hits if h.list_type == "sanctions" and h.score >= 95
        ]
        if strong_sanctions and comp.recommendation == "close_false_positive":
            h = strong_sanctions[0]
            issues.append(
                f"a strong sanctions match ({h.entry_id}, score {h.score:.0f}) "
                "cannot be closed as a false positive without escalation"
            )
        if case.risk and case.risk.tier == "high" and comp.recommendation == "close_false_positive":
            issues.append(
                f"the risk score is high ({case.risk.score:.0f}); closing as a false positive needs explicit "
                "evidence that each risk factor is explained, or change the recommendation"
            )
        specialist_typ = {
            t for k, f in case.findings.items() if k != "compliance_reporting" for t in f.typologies
        }
        unsupported = [t for t in comp.typologies if t not in specialist_typ]
        if unsupported and specialist_typ:
            warnings.append(f"typologies not raised by any specialist: {', '.join(unsupported)}")
    for k, f in case.findings.items():
        if k != "compliance_reporting" and not f.complete:
            warnings.append(f"{k} section is incomplete: {f.error}")
    for e in case.errors:
        if e.where == "supervisor" and "budget" in e.message:
            warnings.append(f"stopped early: {e.message}")
    return ValidationResult(passed=not issues, issues=issues, warnings=warnings)


def validate_node(state: CaseGraphState, runtime: Runtime[OrchestratorContext]) -> dict:
    case = to_case(state)
    result = validate(case)
    if case.findings.get("compliance_reporting"):
        # Day 7 guardrails: tipping-off, data leaks, injection consistency (guardrails/output.py)
        with _session(runtime.context) as db:
            issues, warnings = check_report(db, case)
        result = ValidationResult(
            passed=result.passed and not issues,
            issues=result.issues + issues,
            warnings=result.warnings + warnings,
        )
    repairs = state.get("repairs", 0)
    out: dict[str, Any] = {"validation": result.model_dump(mode="json")}
    if result.passed:
        out["next_node"] = "prepare_approval"
    elif repairs < 1:
        out["next_node"] = "compliance_reporting"
        out["repairs"] = repairs + 1
        out["plan"] = _dump(
            [
                RoutingDecision(
                    next=["compliance_reporting"],
                    reason="Validator: repair pass for " + "; ".join(result.issues)[:400],
                    source="validator",
                    round=state.get("round", 0),
                )
            ]
        )
    else:
        comp = case.findings.get("compliance_reporting")
        out["next_node"] = "prepare_approval" if comp and comp.complete else "dead_letter"
    return out


def prepare_approval_node(state: CaseGraphState, runtime: Runtime[OrchestratorContext]) -> dict:
    ctx = runtime.context
    case = to_case(state)
    case.status = "awaiting_approval"
    with _session(ctx) as db:
        save(db, case)
        record(
            db,
            actor_type="system",
            actor_id="orchestrator",
            on_behalf_of=ctx.principal.user_id,
            action="awaiting_approval",
            case_id=case.case_id,
            outcome="success",
            params={
                "recommendation": (
                    case.findings.get("compliance_reporting") or AgentFinding(agent="", summary="")
                ).recommendation,
                "validation_passed": case.validation.passed if case.validation else None,
            },
        )
    return {"status": "awaiting_approval"}


def _pause(state: CaseGraphState, stage: str) -> dict[str, Any]:
    """What the human sees at an approval pause; also what the decision rules check (approval.py)."""
    case = to_case(state)
    comp = case.findings.get("compliance_reporting")
    approvals = state.get("approvals") or []
    maker = next((a["user_id"] for a in reversed(approvals) if a["decision"] == "approve"), None)
    return {
        "case_id": case.case_id,
        "stage": stage,
        "recommendation": comp.recommendation if comp else None,
        "risk_tier": case.risk.tier if case.risk else None,
        "validation": state.get("validation"),
        "more_info_used": state.get("more_info_used", 0),
        "maker": maker if stage == "mlro" else None,
        "question": "approve | reject | more_info",
    }


def _answer(state: CaseGraphState, stage: str) -> dict:
    answer = interrupt(_pause(state, stage))
    decision = HumanDecision.model_validate({**answer, "stage": stage}).model_dump(mode="json")
    return {"human_decision": decision, "approvals": [decision]}


def human_approval_node(state: CaseGraphState, runtime: Runtime[OrchestratorContext]) -> dict:
    return _answer(state, "review")


def after_review(state: CaseGraphState) -> str:
    d = state["human_decision"]
    if d["decision"] == "more_info":
        return "reopen"
    comp = (state.get("findings") or {}).get("compliance_reporting") or {}
    if d["decision"] == "approve" and comp.get("recommendation") == "draft_sar":
        return "prepare_mlro"
    return "finalise"


def prepare_mlro_node(state: CaseGraphState, runtime: Runtime[OrchestratorContext]) -> dict:
    """Four-eyes rule (7.2): the analyst's approval of a SAR draft is the maker's sign-off."""
    ctx = runtime.context
    case = to_case(state)
    case.status = "awaiting_mlro"
    d = case.human_decision
    with _session(ctx) as db:
        save(db, case)
        record(
            db,
            actor_type="user",
            actor_id=d.user_id,
            action="sar_maker_approval",
            case_id=case.case_id,
            outcome="success",
            params={"reason": d.reason, "next": "MLRO check (four-eyes)"},
        )
    return {"status": "awaiting_mlro"}


def mlro_approval_node(state: CaseGraphState, runtime: Runtime[OrchestratorContext]) -> dict:
    return _answer(state, "mlro")


def after_mlro(state: CaseGraphState) -> str:
    return "reopen" if state["human_decision"]["decision"] == "more_info" else "finalise"


def reopen_node(state: CaseGraphState, runtime: Runtime[OrchestratorContext]) -> dict:
    """`more_info`: the specialists that worked on the case answer the reviewer's question, then
    Compliance & Reporting rewrites the report and the case comes back for approval."""
    ctx = runtime.context
    d = state["human_decision"]
    ran = [a for a in sup.SPECIALISTS if a in (state.get("findings") or {})] or ["investigator"]
    question = f"The human reviewer ({d['user_id']}) asked for more information: {d['reason']}"
    with _session(ctx) as db:
        record(
            db,
            actor_type="user",
            actor_id=d["user_id"],
            action="case_decision",
            case_id=state["case_id"],
            outcome="success",
            params={"decision": "more_info", "stage": d["stage"], "reason": d["reason"], "agents": ran},
        )
    return {
        "status": "in_analysis",
        "pending": ran,
        "requests": dict.fromkeys(ran, question),
        "round": state.get("round", 0) + 1,
        "repairs": 0,
        "validation": None,
        "more_info_used": state.get("more_info_used", 0) + 1,
        "plan": _dump(
            [
                RoutingDecision(
                    next=ran,
                    reason=f"Reviewer asked for more information: {d['reason']}"[:600],
                    source="reviewer",
                    round=state.get("round", 0),
                )
            ]
        ),
    }


STATUS_ON_APPROVE = {
    "close_false_positive": "closed",
    "escalate_l2": "escalated",
    "draft_sar": "sar_drafted",
}


def finalise_node(state: CaseGraphState, runtime: Runtime[OrchestratorContext]) -> dict:
    ctx = runtime.context
    case = to_case(state)
    d = case.human_decision
    comp = case.findings.get("compliance_reporting")
    if d and d.decision == "approve" and comp and comp.recommendation:
        status = STATUS_ON_APPROVE[comp.recommendation]
    else:
        status = "in_analysis"  # rejected: back to the analyst, who can start a fresh run
    case.status = status
    with _session(ctx) as db:
        save(db, case)
        record(
            db,
            actor_type="user",
            actor_id=d.user_id if d else ctx.principal.user_id,
            action="case_decision",
            case_id=case.case_id,
            outcome="success",
            params={
                "decision": d.decision if d else None,
                "stage": d.stage if d else None,
                "status": status,
                "reason": d.reason if d else "",
                "approvers": [a.user_id for a in case.approvals if a.decision == "approve"],
            },
        )
    return {"status": status}


def dead_letter_node(state: CaseGraphState, runtime: Runtime[OrchestratorContext]) -> dict:
    ctx = runtime.context
    case = to_case(state)
    case.status = "failed"
    reason = "; ".join(case.validation.issues) if case.validation else "unknown"
    with _session(ctx) as db:
        save(db, case)
        add_dead_letter(db, case.case_id, "validate", reason, ctx.principal.user_id, resumable=False)
    return {"status": "failed"}


def add_dead_letter(db: Session, case_id: str, stage: str, error: str, user_id: str, resumable: bool) -> None:
    Base.metadata.create_all(db.get_bind(), tables=[DeadLetter.__table__])  # older databases
    db.add(
        DeadLetter(
            case_id=case_id,
            stage=stage,
            error=redact(error)[:4000],
            resumable=resumable,
            created_by=user_id,
            created_at=datetime.now(UTC).replace(tzinfo=None, microsecond=0),
        )
    )
    record(
        db,
        actor_type="system",
        actor_id="orchestrator",
        on_behalf_of=user_id,
        action="dead_letter",
        case_id=case_id,
        outcome="error",
        params={"stage": stage, "resumable": resumable},
    )


# ----------------------------------------------------------------------------- graph
def _transient(e: Exception) -> bool:
    return isinstance(e, OperationalError | sqlite3.OperationalError | ConnectionError | TimeoutError)


RETRY = RetryPolicy(
    max_attempts=3, initial_interval=1.0, backoff_factor=2.0, jitter=True, retry_on=_transient
)


def build_graph(checkpointer: SqliteSaver | None = None):
    g = StateGraph(CaseGraphState, context_schema=OrchestratorContext)
    g.add_node("preprocess", preprocess_node, retry_policy=RETRY)
    g.add_node("triage", triage_node)
    g.add_node("supervisor", supervisor_node, retry_policy=RETRY)
    g.add_node("investigator", _specialist_node("investigator"), retry_policy=RETRY)
    g.add_node("kyc_screening", _specialist_node("kyc_screening"), retry_policy=RETRY)
    g.add_node("compliance_reporting", compliance_node, retry_policy=RETRY)
    g.add_node("validate", validate_node)
    g.add_node("prepare_approval", prepare_approval_node, retry_policy=RETRY)
    g.add_node("human_approval", human_approval_node)
    g.add_node("prepare_mlro", prepare_mlro_node, retry_policy=RETRY)
    g.add_node("mlro_approval", mlro_approval_node)
    g.add_node("reopen", reopen_node, retry_policy=RETRY)
    g.add_node("finalise", finalise_node, retry_policy=RETRY)
    g.add_node("dead_letter", dead_letter_node, retry_policy=RETRY)

    g.add_edge(START, "preprocess")
    g.add_edge("preprocess", "triage")
    g.add_conditional_edges("triage", after_triage, ["supervisor", "compliance_reporting"])
    g.add_conditional_edges(
        "supervisor", after_supervisor, ["investigator", "kyc_screening", "compliance_reporting"]
    )
    g.add_edge("investigator", "supervisor")
    g.add_edge("kyc_screening", "supervisor")
    g.add_edge("compliance_reporting", "validate")
    g.add_conditional_edges(
        "validate",
        lambda s: s["next_node"],
        ["compliance_reporting", "prepare_approval", "dead_letter"],
    )
    g.add_edge("prepare_approval", "human_approval")
    g.add_conditional_edges("human_approval", after_review, ["reopen", "prepare_mlro", "finalise"])
    g.add_edge("prepare_mlro", "mlro_approval")
    g.add_conditional_edges("mlro_approval", after_mlro, ["reopen", "finalise"])
    g.add_conditional_edges("reopen", lambda s: list(s["pending"]), ["investigator", "kyc_screening"])
    g.add_edge("finalise", END)
    g.add_edge("dead_letter", END)
    return g.compile(checkpointer=checkpointer)


def checkpoint_path(db_url: str | None = None) -> Path:
    url = db_url or get_settings().db_url()
    if url.startswith("sqlite:///"):
        return Path(url.removeprefix("sqlite:///")).parent / "checkpoints.db"
    return get_settings().active_data_dir() / "checkpoints.db"


@lru_cache
def _saver(path: str) -> SqliteSaver:
    Path(path).parent.mkdir(parents=True, exist_ok=True)
    saver = SqliteSaver(sqlite3.connect(path, check_same_thread=False))
    saver.setup()
    return saver


def get_checkpointer(db_url: str | None = None) -> SqliteSaver:
    return _saver(str(checkpoint_path(db_url)))


__all__ = [
    "CaseGraphState",
    "Command",
    "OrchestratorContext",
    "add_dead_letter",
    "build_graph",
    "get_checkpointer",
    "policy",
    "to_case",
    "validate",
]
