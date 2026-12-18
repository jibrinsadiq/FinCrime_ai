"""Thin HTTP client for the FinCrime API. The UI holds only the user's access token; all access control,
PII masking and audit happen in the API (decision D23)."""

from __future__ import annotations

import json
import uuid
from collections.abc import Iterator
from typing import Any

import httpx

from fincrime.config import get_settings


class ApiError(Exception):
    def __init__(self, status: int, detail: str) -> None:
        super().__init__(f"{status}: {detail}")
        self.status = status
        self.detail = detail


def _detail(r: httpx.Response) -> str:
    try:
        d = r.json().get("detail", r.text)
    except ValueError:
        d = r.text
    return d if isinstance(d, str) else json.dumps(d)


class Api:
    def __init__(self, token: str | None = None, base_url: str | None = None) -> None:
        s = get_settings()
        self.base_url = (base_url or s.api_url).rstrip("/")
        self.timeout = s.api_timeout_seconds
        self.token = token

    def _headers(self, extra: dict[str, str] | None = None) -> dict[str, str]:
        h = {"Authorization": f"Bearer {self.token}"} if self.token else {}
        return h | (extra or {})

    def request(self, method: str, path: str, **kw: Any) -> httpx.Response:
        headers = self._headers(kw.pop("headers", None))
        try:
            r = httpx.request(method, self.base_url + path, headers=headers, timeout=self.timeout, **kw)
        except httpx.HTTPError as e:
            raise ApiError(0, f"API not reachable at {self.base_url} ({type(e).__name__})") from e
        if r.status_code >= 400:
            raise ApiError(r.status_code, _detail(r))
        return r

    def get(self, path: str, **params: Any) -> Any:
        return self.request("GET", path, params={k: v for k, v in params.items() if v is not None}).json()

    def post(self, path: str, body: Any = None, idempotency_key: str | None = None, **params: Any) -> Any:
        headers = {"Idempotency-Key": idempotency_key} if idempotency_key else None
        return self.request("POST", path, json=body, params=params or None, headers=headers).json()

    def download(self, path: str, **params: Any) -> bytes:
        return self.request("GET", path, params=params).content

    def stream_run(self, case_id: str, fresh: bool = False) -> Iterator[dict[str, Any]]:
        """POST /cases/{id}/run?stream=true and yield one event per completed graph step."""
        url = f"{self.base_url}/cases/{case_id}/run"
        params = {"stream": "true", "fresh": str(fresh).lower()}
        try:
            with httpx.stream("POST", url, params=params, headers=self._headers(), timeout=self.timeout) as r:
                if r.status_code >= 400:
                    r.read()
                    raise ApiError(r.status_code, _detail(r))
                for line in r.iter_lines():
                    if line.startswith("data: "):
                        yield json.loads(line[6:])
        except httpx.HTTPError as e:
            raise ApiError(0, f"API not reachable at {self.base_url} ({type(e).__name__})") from e

    # dev login (mock Entra user picker)
    def dev_users(self) -> list[dict[str, Any]]:
        return self.get("/auth/dev-users")

    def dev_token(self, user_id: str) -> str:
        return self.post("/auth/dev-token", {"user_id": user_id})["access_token"]


def new_key() -> str:
    return uuid.uuid4().hex
