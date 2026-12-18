"""Tracing for case runs (Day 8, decision D23): Langfuse on top of OpenTelemetry.

One trace per case run: the LangGraph run is the root, with every node, agent step, tool call and
LLM call (model, tokens, latency, cost) below it. Traces are grouped by case (Langfuse session =
case id) and tagged with the user and run mode.

Off unless LANGFUSE_PUBLIC_KEY and LANGFUSE_SECRET_KEY are set, so tests and offline runs send
nothing. Everything exported passes through the PII redactor first (names, e-mails, IBANs ...).
"""

from __future__ import annotations

import logging
from functools import lru_cache
from typing import Any

from fincrime.config import Settings, get_settings

log = logging.getLogger("fincrime.observability")


def tracing_enabled(settings: Settings | None = None) -> bool:
    s = settings or get_settings()
    return bool(s.langfuse_public_key and s.langfuse_secret_key)


def _mask(*, data: Any, **_: Any) -> Any:
    """Langfuse mask hook: redact PII in every exported input/output before it leaves the process."""
    from fincrime.guardrails.pii import name_pattern, redact_obj

    try:
        if data is not None and not isinstance(data, dict | list | str | int | float | bool):
            data = str(data)  # message objects etc.: redact their text form
        return redact_obj(data, name_pattern())
    except Exception:  # never let masking break a run; drop the payload instead
        return "<redaction failed>"


@lru_cache
def _client(public_key: str, secret_key: str, host: str, environment: str) -> Any:
    from langfuse import Langfuse

    return Langfuse(
        public_key=public_key,
        secret_key=secret_key,
        base_url=host,
        environment=environment,
        mask=_mask,
    )


def get_client(settings: Settings | None = None) -> Any | None:
    s = settings or get_settings()
    if not tracing_enabled(s):
        return None
    assert s.langfuse_public_key and s.langfuse_secret_key
    return _client(
        s.langfuse_public_key.get_secret_value(),
        s.langfuse_secret_key.get_secret_value(),
        s.langfuse_host,
        s.langfuse_environment,
    )


def run_config(case_id: str, user_id: str, mode: str, settings: Settings | None = None) -> dict[str, Any]:
    """Extra LangGraph run config: Langfuse callbacks plus trace attributes, or {} when tracing is off."""
    s = settings or get_settings()
    client = get_client(s)
    if client is None:
        return {}
    try:
        from langfuse.langchain import CallbackHandler

        assert s.langfuse_public_key
        handler = CallbackHandler(public_key=s.langfuse_public_key.get_secret_value())
    except Exception as e:  # tracing must never stop a case
        log.warning("tracing disabled for this run: %s", type(e).__name__)
        return {}
    return {
        "callbacks": [handler],
        "run_name": f"case_{mode}",
        "metadata": {
            "langfuse_session_id": case_id,
            "langfuse_user_id": user_id,
            "langfuse_tags": ["fincrime", mode, s.llm_model],
            "case_id": case_id,
            "app_mode": s.app_mode,
        },
    }


def flush() -> None:
    client = get_client()
    if client is not None:
        try:
            client.flush()
        except Exception as e:
            log.warning("trace flush failed: %s", type(e).__name__)
