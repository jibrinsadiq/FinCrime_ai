"""Microsoft Entra ID sign-in for the Streamlit UI with MSAL (stretch S.1, AUTH_MODE=entra).

Authorization-code flow with PKCE for a confidential web client: the UI sends the user to Entra, Entra
redirects back to the UI with a code, and the UI exchanges it for an access token to the FinCrime API
(scopes Cases.Read and Cases.Create). The API then validates that token against the tenant's keys.

Streamlit starts a new session when the browser comes back from Entra, so the pending flow is kept
server-side, keyed by its random `state`, for up to 10 minutes. Tokens stay in the Streamlit session only.
See docs/19_entra_id_setup.md for the app registrations.
"""

from __future__ import annotations

import threading
import time
from typing import Any

from fincrime.config import Settings, get_settings

FLOW_TTL_SECONDS = 600
_flows: dict[str, tuple[float, dict[str, Any]]] = {}
_lock = threading.Lock()


def _app(settings: Settings) -> Any:
    import msal

    secret = settings.entra_ui_client_secret.get_secret_value() if settings.entra_ui_client_secret else None
    return msal.ConfidentialClientApplication(
        settings.entra_ui_client_id,
        authority=f"{settings.entra_authority_host}/{settings.auth_tenant_id}",
        client_credential=secret,
    )


def configured(settings: Settings | None = None) -> list[str]:
    """Missing settings, as environment variable names (empty when sign-in can work)."""
    s = settings or get_settings()
    missing = []
    if s.auth_tenant_id in ("", "fincrime-local-tenant"):
        missing.append("AUTH_TENANT_ID")
    if not s.auth_audience.startswith("api://") or s.auth_audience == "api://fincrime-api":
        missing.append("AUTH_AUDIENCE")
    if not s.entra_ui_client_id:
        missing.append("ENTRA_UI_CLIENT_ID")
    if not s.entra_ui_client_secret:
        missing.append("ENTRA_UI_CLIENT_SECRET")
    return missing


def start(settings: Settings | None = None) -> str:
    """Begin a sign-in: returns the Entra URL to send the browser to."""
    s = settings or get_settings()
    flow = _app(s).initiate_auth_code_flow(s.entra_api_scopes, redirect_uri=s.entra_ui_redirect_uri)
    now = time.time()
    with _lock:
        for k in [k for k, (t, _) in _flows.items() if now - t > FLOW_TTL_SECONDS]:
            del _flows[k]
        _flows[flow["state"]] = (now, flow)
    return str(flow["auth_uri"])


def finish(query: dict[str, str], settings: Settings | None = None) -> str:
    """Complete a sign-in from the redirect's query parameters; returns the API access token."""
    s = settings or get_settings()
    with _lock:
        entry = _flows.pop(query.get("state", ""), None)
    if entry is None or time.time() - entry[0] > FLOW_TTL_SECONDS:
        raise ValueError("sign-in expired or was started in another browser; please try again")
    if "error" in query:
        raise ValueError(query.get("error_description") or query["error"])
    result = _app(s).acquire_token_by_auth_code_flow(entry[1], query, scopes=s.entra_api_scopes)
    if "access_token" not in result:
        raise ValueError(result.get("error_description") or result.get("error") or "no access token returned")
    return str(result["access_token"])
