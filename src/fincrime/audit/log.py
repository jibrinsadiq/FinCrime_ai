"""Append-only audit log with a SHA-256 hash chain (tamper evident).

Each row's hash covers its own content plus the previous row's hash, so editing or deleting any
earlier row breaks verification of every row after it.
"""

from __future__ import annotations

import hashlib
import json
import threading
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from fincrime.db.models import AuditLog

GENESIS = "0" * 64
# Agents can run in parallel threads (Day 4). Appends are serialised so the chain never forks.
_CHAIN_LOCK = threading.RLock()
_FIELDS = (
    "ts",
    "actor_type",
    "actor_id",
    "on_behalf_of",
    "action",
    "tool",
    "params_hash",
    "case_id",
    "resource_ids",
    "outcome",
    "model",
    "prompt_version",
    "trace_id",
    "prev_hash",
)


def params_hash(params: Any) -> str:
    return hashlib.sha256(json.dumps(params, sort_keys=True, default=str).encode()).hexdigest()


def _row_hash(values: dict[str, Any]) -> str:
    payload = json.dumps({k: values.get(k) for k in _FIELDS}, sort_keys=True, default=str)
    return hashlib.sha256(payload.encode()).hexdigest()


def record(
    session: Session,
    *,
    actor_type: str,
    actor_id: str,
    action: str,
    outcome: str,
    on_behalf_of: str | None = None,
    tool: str | None = None,
    params: Any = None,
    case_id: str | None = None,
    resource_ids: list[str] | None = None,
    model: str | None = None,
    prompt_version: str | None = None,
    trace_id: str | None = None,
    commit: bool = True,
) -> AuditLog:
    with _CHAIN_LOCK:
        last = session.scalars(select(AuditLog).order_by(AuditLog.audit_id.desc()).limit(1)).first()
        values = dict(
            ts=datetime.now(UTC).replace(tzinfo=None, microsecond=0),
            actor_type=actor_type,
            actor_id=actor_id,
            on_behalf_of=on_behalf_of,
            action=action,
            tool=tool,
            params_hash=params_hash(params) if params is not None else None,
            case_id=case_id,
            resource_ids=resource_ids or [],
            outcome=outcome,
            model=model,
            prompt_version=prompt_version,
            trace_id=trace_id,
            prev_hash=last.hash if last else GENESIS,
        )
        row = AuditLog(**values, hash=_row_hash(values))
        session.add(row)
        if commit:
            session.commit()
    return row


def verify_chain(session: Session) -> tuple[bool, int | None]:
    """Return (ok, first_bad_audit_id)."""
    prev = GENESIS
    for row in session.scalars(select(AuditLog).order_by(AuditLog.audit_id)):
        values = {k: getattr(row, k) for k in _FIELDS}
        if row.prev_hash != prev or _row_hash(values) != row.hash:
            return False, row.audit_id
        prev = row.hash
    return True, None
