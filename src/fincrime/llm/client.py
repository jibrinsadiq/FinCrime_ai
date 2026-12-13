"""LLM access behind one function, so the provider is a config value (decision D1/D15).

`get_chat_model()` returns a LangChain chat model that supports tool calling:
- openai: ChatOpenAI with the key from .env (SecretStr, never logged)
- mock:   MockChatModel, which replays scripted AIMessages (free, deterministic, for tests)
Other providers (azure_openai, anthropic, ollama) can be added here without touching the agents.
"""

from __future__ import annotations

from collections.abc import Callable, Sequence
from typing import Any

from langchain_core.language_models.chat_models import BaseChatModel
from langchain_core.messages import AIMessage, BaseMessage
from langchain_core.outputs import ChatGeneration, ChatResult
from pydantic import ConfigDict

from fincrime.config import Settings, get_settings

Script = Callable[[list[BaseMessage], list[str]], AIMessage]


class LLMConfigError(RuntimeError):
    pass


class MockChatModel(BaseChatModel):
    """Deterministic stand-in for a real model.

    `script` is called with the conversation so far and the names of the bound tools, and returns
    the next AIMessage (usually one with tool_calls). This lets tests drive an agent exactly.
    """

    model_config = ConfigDict(arbitrary_types_allowed=True)
    script: Script
    bound_tools: list[str] = []
    calls: int = 0

    @property
    def _llm_type(self) -> str:
        return "mock"

    def bind_tools(
        self, tools: Sequence[Any], *, tool_choice: str | None = None, **kwargs: Any
    ) -> MockChatModel:
        names = [getattr(t, "name", None) or getattr(t, "__name__", str(t)) for t in tools]
        return MockChatModel(script=self.script, bound_tools=names)

    def _generate(
        self,
        messages: list[BaseMessage],
        stop: list[str] | None = None,
        run_manager: Any = None,
        **kwargs: Any,
    ) -> ChatResult:
        self.calls += 1
        msg = self.script(messages, self.bound_tools)
        msg.usage_metadata = msg.usage_metadata or {"input_tokens": 0, "output_tokens": 0, "total_tokens": 0}
        return ChatResult(generations=[ChatGeneration(message=msg)])


def get_chat_model(
    settings: Settings | None = None, script: Script | None = None, model: str | None = None
) -> BaseChatModel:
    settings = settings or get_settings()
    provider = "mock" if script is not None or settings.app_mode == "mock" else settings.llm_provider
    if provider == "mock":
        if script is None:
            raise LLMConfigError("mock mode needs a script; set APP_MODE=live to use a real model")
        return MockChatModel(script=script)
    if provider == "openai":
        if settings.openai_api_key is None:
            raise LLMConfigError("OPENAI_API_KEY is not set in .env")
        from langchain_openai import ChatOpenAI

        return ChatOpenAI(
            model=model or settings.llm_model,
            api_key=settings.openai_api_key,
            temperature=0,
            timeout=settings.llm_timeout_seconds,
            max_retries=settings.llm_max_retries,
        )
    raise LLMConfigError(f"LLM provider '{provider}' is not wired up yet")
