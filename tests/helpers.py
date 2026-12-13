"""Scripted mock LLM helpers for agent tests."""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

from langchain_core.messages import AIMessage, BaseMessage

from fincrime.auth.tokens import Principal
from fincrime.llm.client import MockChatModel

Step = (
    tuple[str, dict[str, Any]] | list[tuple[str, dict[str, Any]]] | Callable[[list[BaseMessage]], AIMessage]
)


def scripted(steps: list[Step]) -> MockChatModel:
    """Each model turn plays the next step: one tool call, several, or a custom message."""

    def script(messages: list[BaseMessage], tools: list[str]) -> AIMessage:
        turn = sum(1 for m in messages if isinstance(m, AIMessage))
        step = steps[min(turn, len(steps) - 1)]
        if callable(step):
            return step(messages)
        calls = step if isinstance(step, list) else [step]
        return AIMessage(
            content="",
            tool_calls=[{"name": n, "args": a, "id": f"call_{turn}_{i}"} for i, (n, a) in enumerate(calls)],
        )

    return MockChatModel(script=script)


def principal(user: dict) -> Principal:
    return Principal(
        user["user_id"],
        user["display_name"],
        tuple(user["roles"]),
        user["region"],
        user["business_unit"],
        user["pii_access"],
        user["pep_clearance"],
    )
