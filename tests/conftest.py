"""Shared fixtures: one small synthetic dataset and key pair in a temp folder per test session."""

from __future__ import annotations

import json
import os
from pathlib import Path

import pytest


@pytest.fixture(scope="session")
def env(tmp_path_factory: pytest.TempPathFactory) -> Path:
    root = tmp_path_factory.mktemp("fincrime")
    os.environ["DATABASE_URL"] = f"sqlite:///{(root / 'small' / 'fincrime.db').as_posix()}"
    os.environ["AUTH_KEY_DIR"] = str(root / "keys")
    os.environ["APP_MODE"] = "mock"
    from fincrime.config import get_settings

    get_settings.cache_clear()
    from fincrime.data.loader import generate_and_load

    generate_and_load("small", 42, out_dir=root / "small", copy_golden=False)
    return root


@pytest.fixture(scope="session")
def golden(env: Path) -> list[dict]:
    return [json.loads(line) for line in (env / "small" / "golden_cases.jsonl").read_text().splitlines()]


@pytest.fixture(scope="session")
def users(env: Path) -> dict[str, dict]:
    from fincrime.cli import _users

    return {u["user_id"]: u for u in _users()}


@pytest.fixture(scope="session")
def client(env: Path):
    from fastapi.testclient import TestClient

    from fincrime.api.main import app

    return TestClient(app)


@pytest.fixture(scope="session")
def auth(users: dict[str, dict]):
    from fincrime.auth.tokens import issue_token

    def headers(user_id: str, **overrides) -> dict[str, str]:
        return {"Authorization": f"Bearer {issue_token(users[user_id], **overrides)}"}

    return headers


@pytest.fixture
def db(env: Path):
    from fincrime.config import get_settings
    from fincrime.db.session import session_scope

    yield from session_scope(get_settings().db_url())


@pytest.fixture
def live_rag(env: Path, monkeypatch: pytest.MonkeyPatch):
    """Live tests: retrieval uses OpenAI embeddings and the LLM reranker (APP_MODE=live)."""
    from fincrime.config import get_settings
    from fincrime.knowledge.index import reset_cache

    monkeypatch.setenv("APP_MODE", "live")
    get_settings.cache_clear()
    if get_settings().openai_api_key is None:
        monkeypatch.setenv("APP_MODE", "mock")
        get_settings.cache_clear()
        pytest.skip("OPENAI_API_KEY not set in .env")
    reset_cache()
    yield
    monkeypatch.setenv("APP_MODE", "mock")
    get_settings.cache_clear()
    reset_cache()
