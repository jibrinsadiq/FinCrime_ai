"""Application settings, read from environment variables and the project's .env file.

Secrets are typed as SecretStr so they never appear in logs or reprs.
"""

from __future__ import annotations

from functools import lru_cache
from pathlib import Path
from typing import Literal

from pydantic import Field, SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict

PROJECT_ROOT = Path(__file__).resolve().parents[2]

# FATF "call for action" jurisdictions at the time of writing. Review against the current FATF list.
DEFAULT_HIGH_RISK_COUNTRIES = ["IR", "KP", "MM"]


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=PROJECT_ROOT / ".env", env_file_encoding="utf-8", extra="ignore"
    )

    app_mode: Literal["live", "mock"] = "mock"

    # LLM (used from Day 3)
    llm_provider: Literal["openai", "azure_openai", "anthropic", "ollama", "mock"] = "openai"
    openai_api_key: SecretStr | None = None
    llm_model: str = "gpt-4.1-mini"
    embed_model: str = "text-embedding-3-small"
    llm_timeout_seconds: float = 60.0  # 30 s timed out on large multi-account tool results
    llm_max_retries: int = 3  # transient errors (429/5xx), exponential backoff inside the client
    agent_max_steps: int = 8  # tool calls per specialist invocation
    agent_timeout_seconds: float = 90.0
    # Day 4: supervisor orchestration (decision D16)
    llm_fallback_model: str | None = "gpt-4o-mini"  # secondary model when the primary keeps failing
    supervisor_max_steps: int = 4  # supervisor decisions per case
    supervisor_max_rounds: int = 2  # specialist rounds: the first plus at most one follow-up
    case_token_budget: int = 250_000  # input + output tokens per case; over budget -> wrap up
    case_timeout_seconds: float = 300.0  # wall clock per case; over time -> wrap up

    # Day 5: hybrid RAG (decision D17)
    embed_provider: Literal["auto", "openai", "hash"] = "auto"  # auto: hash in mock mode, else openai
    qdrant_url: str | None = None  # e.g. http://localhost:6333; unset = embedded local Qdrant on disk
    qdrant_api_key: SecretStr | None = None
    qdrant_collection: str = "fincrime_kb"
    reranker: Literal["auto", "llm", "lexical", "none"] = "auto"  # auto: llm when live, else lexical
    rerank_model: str | None = None  # default: llm_model
    rag_candidates: int = 20  # results kept from each of BM25 and vector search before fusion
    rag_rrf_k: int = 60

    # Day 6: XGBoost risk model (decision D18)
    risk_model_dir: str | None = None  # default: <active data dir>/models

    # Day 7: evaluation (decision D19)
    judge_model: str | None = None  # LLM judge for faithfulness/relevance; default: llm_model
    eval_workers: int = 3  # golden cases run in parallel by `fincrime eval --mode live`
    # USD per 1M tokens (input, output). Check https://openai.com/api/pricing before relying on costs.
    llm_prices: dict[str, list[float]] = Field(
        default_factory=lambda: {
            "gpt-4.1-mini": [0.40, 1.60],
            "gpt-4o-mini": [0.15, 0.60],
            "gpt-4.1": [2.00, 8.00],
        }
    )

    # Data
    data_size: Literal["small", "full"] = "small"
    data_seed: int = 42
    cash_threshold_usd: float = 10_000.0
    high_risk_countries: list[str] = Field(default_factory=lambda: list(DEFAULT_HIGH_RISK_COUNTRIES))
    database_url: str | None = None  # default: sqlite file under data/generated/<size>/

    # Auth (mock Entra ID). RS256 key pair lives in .keys/ (git-ignored).
    auth_tenant_id: str = "fincrime-local-tenant"
    auth_audience: str = "api://fincrime-api"
    auth_key_dir: Path = PROJECT_ROOT / ".keys"
    token_lifetime_minutes: int = 60
    jwt_secret: SecretStr | None = None  # not used by RS256; kept so existing .env files load
    # Day 8 (D23): dev-only login for the Streamlit user picker (POST /auth/dev-token).
    # Anyone who can reach the API can then act as any mock user, so turn it off for any shared deploy.
    auth_dev_login: bool = True

    # Stretch S.1: real Microsoft Entra ID. With AUTH_MODE=entra the API validates tokens from the tenant's
    # JWKS (AUTH_TENANT_ID = the tenant GUID, AUTH_AUDIENCE = the API app's Application ID URI), roles come
    # from the token's app roles and ABAC attributes from the users table (matched on oid, then e-mail).
    # The dev login is always off in this mode. The UI signs in with MSAL (auth-code flow).
    auth_mode: Literal["local", "entra"] = "local"
    entra_api_client_id: str = ""  # API app registration's client id (v2 tokens may carry it as aud)
    entra_ui_client_id: str = ""  # UI app registration (confidential web client)
    entra_ui_client_secret: SecretStr | None = None
    entra_ui_redirect_uri: str = "http://localhost:8501"
    entra_authority_host: str = "https://login.microsoftonline.com"

    # Stretch S.4: graph store. networkx = built from SQL per request (D7); neo4j = read from a Neo4j
    # database loaded with `fincrime neo4j-load` (docker compose --profile neo4j).
    graph_backend: Literal["networkx", "neo4j"] = "networkx"
    neo4j_uri: str = "bolt://localhost:7687"
    neo4j_user: str = "neo4j"
    neo4j_password: SecretStr | None = None
    neo4j_database: str = "neo4j"

    # Day 8: tracing (D23). Langfuse is on only when both keys are set; it exports OpenTelemetry spans.
    langfuse_public_key: SecretStr | None = None
    langfuse_secret_key: SecretStr | None = None
    langfuse_host: str = "http://localhost:3000"
    langfuse_environment: str = "local"

    # Day 8: Streamlit UI
    api_url: str = "http://127.0.0.1:8000"  # where the UI reaches the API
    api_timeout_seconds: float = 600.0  # a live case run takes 1-2 minutes

    @property
    def auth_issuer(self) -> str:
        # Same shape as an Entra ID v2.0 issuer, with a local tenant id (the real tenant in entra mode).
        return f"{self.entra_authority_host}/{self.auth_tenant_id}/v2.0"

    @property
    def entra_jwks_url(self) -> str:
        return f"{self.entra_authority_host}/{self.auth_tenant_id}/discovery/v2.0/keys"

    @property
    def entra_api_scopes(self) -> list[str]:
        """Delegated scopes the UI asks for: the API's Cases.Read and Cases.Create."""
        return [f"{self.auth_audience}/{s}" for s in ("Cases.Read", "Cases.Create")]

    @property
    def dev_login_enabled(self) -> bool:
        return self.auth_dev_login and self.auth_mode == "local"

    def data_dir(self, size: str | None = None) -> Path:
        return PROJECT_ROOT / "data" / "generated" / (size or self.data_size)

    def active_data_dir(self) -> Path:
        """Folder holding the active database and its generated documents."""
        url = self.db_url()
        if url.startswith("sqlite:///"):
            return Path(url.removeprefix("sqlite:///")).parent
        return self.data_dir()

    def db_url(self, size: str | None = None) -> str:
        if self.database_url and size is None:
            return self.database_url
        return f"sqlite:///{(self.data_dir(size) / 'fincrime.db').as_posix()}"


@lru_cache
def get_settings() -> Settings:
    return Settings()
