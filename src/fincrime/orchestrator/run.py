"""Start, stream, resume and decide case runs. Used by the API, the CLI and the tests.

Each case is one checkpointed LangGraph thread (thread id = case id):
- start:   a new run (or `fresh=True` to discard an earlier run of the case);
- resume:  if the last run stopped part-way (crash, kill, error), it continues from the last
           completed step; finished steps are not repeated;
- decide:  answers a human approval pause; who may answer what is in approval.py (Day 7):
           role checks per recommendation, four-eyes on SAR drafts, one more_info loop-back.
Errors that escape every retry and fallback put the case in the dead-letter queue as resumable.
"""

from __future__ import annotations

from collections.abc import Callable, Iterator
from typing import Any, Literal

from langgraph.types import Command
from pydantic import BaseModel

from fincrime.auth import policy
from fincrime.auth.tokens import Principal
from fincrime.case.state import InvestigationCase
from fincrime.config import Settings, get_settings
from fincrime.db.models import Case, DeadLetter
from fincrime.db.session import session_scope
from fincrime.llm.client import get_chat_model
from fincrime.orchestrator.approval import check_decision
from fincrime.orchestrator.graph import (
    OrchestratorContext,
    add_dead_letter,
    build_graph,
    get_checkpointer,
    to_case,
)
from fincrime.services import access

Mode = Literal["start", "resume", "decide"]


class RunResult(BaseModel):
    case: InvestigationCase | None
    status: str
    awaiting_approval: bool = False
    pause: dict[str, Any] | None = None  # the open approval pause: stage, recommendation, maker ...
    next: list[str] = []  # graph steps still to run (empty when finished or paused)
    error: str | None = None
    events: list[dict[str, Any]] = []


def live_context(
    principal: Principal, settings: Settings | None = None, db_url: str | None = None
) -> OrchestratorContext:
    """Context with the configured real models (primary + fallback)."""
    settings = settings or get_settings()
    primary = get_chat_model(settings)
    fallback = (
        get_chat_model(settings, model=settings.llm_fallback_model) if settings.llm_fallback_model else None
    )
    return OrchestratorContext(
        principal=principal,
        llm_for=lambda _agent: primary,
        fallback_for=(lambda _agent: fallback) if fallback is not None else None,
        model_name=settings.llm_model,
        fallback_name=settings.llm_fallback_model,
        db_url=db_url,
    )


def _summary(node: str, update: dict[str, Any]) -> dict[str, Any]:
    ev: dict[str, Any] = {"node": node}
    if not isinstance(update, dict):
        return ev
    if update.get("plan"):
        last = update["plan"][-1]
        ev.update(next=last["next"], reason=last["reason"], source=last["source"])
    for name, f in (update.get("findings") or {}).items():
        ev.update(
            agent=name,
            complete=f["complete"],
            typologies=f["typologies"],
            confidence=f["confidence"],
            recommendation=f.get("recommendation"),
        )
    if update.get("validation"):
        ev["validation"] = update["validation"]
    if update.get("status"):
        ev["status"] = update["status"]
    if update.get("errors"):
        ev["errors"] = [e["message"] for e in update["errors"]]
    return ev


def authorize(case_id: str, p: Principal, mode: Mode, db_url: str | None = None) -> None:
    """RBAC + ABAC. Raises policy.PermissionDenied."""
    for db in session_scope(db_url or get_settings().db_url()):
        policy.require(p, "cases:read" if mode == "decide" else "cases:investigate")
        access.case(db, p, case_id)  # ABAC: region, business unit, restricted (PEP) cases


def stream_case(
    case_id: str,
    ctx: OrchestratorContext,
    mode: Mode = "start",
    *,
    fresh: bool = False,
    decision: dict[str, Any] | None = None,
) -> Iterator[dict[str, Any]]:
    """Run (or resume) a case and yield one status event per completed graph step.

    The last event has `"node": "end"` with the final status.
    """
    p = ctx.principal
    url = ctx.db_url or get_settings().db_url()
    authorize(case_id, p, mode, url)
    saver = get_checkpointer(url)
    graph = build_graph(saver)
    config = {"configurable": {"thread_id": case_id}}
    snap = graph.get_state(config)
    inp: Any

    if mode == "decide":
        if not snap.interrupts:
            raise ValueError(f"{case_id} is not waiting for a decision")
        decision = {k: v for k, v in (decision or {}).items() if k in ("decision", "reason")}
        check_decision(p, snap.interrupts[0].value, decision)  # PermissionDenied / DecisionError
        inp = Command(resume={**decision, "user_id": p.user_id, "roles": list(p.roles)})
    elif mode == "resume":
        if not snap.next:
            raise ValueError(f"{case_id} has no unfinished run to resume")
        if snap.interrupts:
            raise ValueError(f"{case_id} is waiting for a human decision, not for a resume")
        inp = None
    else:
        if snap.values and not fresh:
            if snap.next and not snap.interrupts:
                inp = None  # an earlier run stopped part-way: continue it
                yield {"node": "resume", "from": list(snap.next)}
            else:
                yield _end(graph, config, note="already run; pass fresh=True to run it again")
                return
        else:
            if snap.values:
                saver.delete_thread(case_id)
            inp = {"case_id": case_id}

    from fincrime import observability

    run_config = {**config, **observability.run_config(case_id, p.user_id, mode)}  # Day 8 tracing
    try:
        for chunk in graph.stream(inp, run_config, context=ctx, stream_mode="updates", durability="sync"):
            for node, update in chunk.items():
                if node == "__interrupt__":
                    stage = update[0].value.get("stage") if update else "review"
                    yield {
                        "node": "mlro_approval" if stage == "mlro" else "human_approval",
                        "status": "awaiting_mlro" if stage == "mlro" else "awaiting_approval",
                        "stage": stage,
                    }
                else:
                    yield _summary(node, update)
    except Exception as e:
        stage = ",".join(graph.get_state(config).next) or "unknown"
        msg = f"{type(e).__name__}: {str(e)[:500]}"
        for db in session_scope(url):
            add_dead_letter(db, case_id, stage, msg, p.user_id, resumable=True)
            row = db.get(Case, case_id)
            row.status = "failed"
            db.commit()
        yield {"node": "end", "status": "failed", "error": msg, "next": stage.split(","), "resumable": True}
        return
    finally:
        observability.flush()
    if inp is None or mode == "resume":
        _resolve_dead_letters(url, case_id)
    yield _end(graph, config)


def _resolve_dead_letters(url: str, case_id: str) -> None:
    for db in session_scope(url):
        bind = db.get_bind()
        if not bind.dialect.has_table(bind.connect(), DeadLetter.__tablename__):
            return
        for row in db.query(DeadLetter).filter_by(case_id=case_id, status="open", resumable=True):
            row.status = "resolved"
        db.commit()


def _end(graph: Any, config: dict, note: str | None = None) -> dict[str, Any]:
    snap = graph.get_state(config)
    status = snap.values.get("status", "new") if snap.values else "new"
    ev: dict[str, Any] = {"node": "end", "status": status, "next": list(snap.next)}
    if snap.interrupts:
        ev["awaiting_approval"] = True
        ev["stage"] = snap.interrupts[0].value.get("stage")
    if note:
        ev["note"] = note
    return ev


def run_case(
    case_id: str,
    ctx: OrchestratorContext,
    mode: Mode = "start",
    *,
    fresh: bool = False,
    decision: dict[str, Any] | None = None,
    on_event: Callable[[dict[str, Any]], None] | None = None,
) -> RunResult:
    events = []
    for ev in stream_case(case_id, ctx, mode, fresh=fresh, decision=decision):
        events.append(ev)
        if on_event:
            on_event(ev)
    end = events[-1]
    snap = build_graph(get_checkpointer(ctx.db_url)).get_state({"configurable": {"thread_id": case_id}})
    return RunResult(
        case=to_case(snap.values) if snap.values.get("base") else None,
        status=end["status"],
        awaiting_approval=bool(snap.interrupts),
        pause=snap.interrupts[0].value if snap.interrupts else None,
        next=list(snap.next),
        error=end.get("error"),
        events=events,
    )


def get_run(case_id: str, db_url: str | None = None) -> RunResult | None:
    snap = build_graph(get_checkpointer(db_url)).get_state({"configurable": {"thread_id": case_id}})
    if not snap.values:
        return None
    return RunResult(
        case=to_case(snap.values) if snap.values.get("base") else None,
        status=snap.values.get("status", "new"),
        awaiting_approval=bool(snap.interrupts),
        pause=snap.interrupts[0].value if snap.interrupts else None,
        next=list(snap.next),
    )


__all__ = ["RunResult", "authorize", "get_run", "live_context", "run_case", "stream_case"]
