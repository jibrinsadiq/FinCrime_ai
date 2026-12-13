"""Run the specialist agents on a case (Day 3: fixed order; Day 4 adds the Supervisor).

preprocess (deterministic) → Investigator → KYC & Screening → Compliance & Reporting
"""

from __future__ import annotations

from collections.abc import Callable
from datetime import UTC, datetime

from langchain_core.language_models.chat_models import BaseChatModel
from sqlalchemy.orm import Session

from fincrime.agents.runner import run_agent
from fincrime.audit.log import record
from fincrime.auth.tokens import Principal
from fincrime.case.state import InvestigationCase
from fincrime.db.models import Case
from fincrime.services.preprocess import preprocess
from fincrime.tools.registry import ToolContext

SPECIALISTS = ["investigator", "kyc_screening", "compliance_reporting"]
LLMFactory = Callable[[str], BaseChatModel]  # agent name -> chat model


def investigate(
    db: Session,
    p: Principal,
    case_id: str,
    llm_for: LLMFactory,
    agents: list[str] | None = None,
    model_name: str | None = None,
) -> InvestigationCase:
    case = preprocess(db, p, case_id)
    record(
        db,
        actor_type="user",
        actor_id=p.user_id,
        action="investigation_started",
        case_id=case_id,
        outcome="success",
        params={"agents": agents or SPECIALISTS},
    )
    for agent in agents or SPECIALISTS:
        ctx = ToolContext(db=db, principal=p, case=case, agent=agent)
        run_agent(agent, ctx, llm_for(agent), model_name)
    save(db, case)
    return case


def save(db: Session, case: InvestigationCase) -> None:
    row = db.get(Case, case.case_id)
    row.state_json = case.model_dump(mode="json")
    row.status = case.status
    row.updated_at = datetime.now(UTC).replace(tzinfo=None, microsecond=0)
    db.commit()
