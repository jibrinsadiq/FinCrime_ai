"""Human approval rules (Day 7, decision D19; docs/08_governance.md §8.2).

The graph pauses twice at most:

    review ──approve (close / escalate)──────────────────────────► finalise
       │   ──approve (draft_sar)──► mlro (four-eyes checker) ──approve──► finalise (sar_drafted)
       │   ──reject──► finalise (back to the analyst)            ──reject──► finalise
       └── more_info (once) ──► specialists re-run with the reviewer's question ──► review again

Who may answer which pause:

| Pause  | Decision                                | Permission needed           |
|--------|-----------------------------------------|-----------------------------|
| review | approve close_false_positive (not high) | cases:decide_routine (L1+)  |
| review | approve close_false_positive, high risk | cases:decide (L2, MLRO)     |
| review | approve escalate_l2                     | cases:decide_routine (L1+)  |
| review | approve draft_sar (maker)               | cases:decide (L2, MLRO)     |
| review | reject / more_info                      | cases:decide_routine (L1+)  |
| mlro   | any (checker)                           | sar:approve (MLRO), and not the maker |

The rules live here, outside the graph, so the API, the CLI and the tests enforce the same thing
before the paused graph is resumed.
"""

from __future__ import annotations

from typing import Any

from fincrime.auth import policy
from fincrime.auth.tokens import Principal

MAX_MORE_INFO = 1
NEEDS_REASON = ("reject", "more_info")


class DecisionError(ValueError):
    """The decision is well-formed but not acceptable now (HTTP 409/422)."""


def required_permission(pause: dict[str, Any], decision: str) -> str:
    stage = pause.get("stage", "review")
    if stage == "mlro":
        return "sar:approve"
    if decision != "approve":
        return "cases:decide_routine"
    rec = pause.get("recommendation")
    if rec == "draft_sar":
        return "cases:decide"
    if rec == "close_false_positive" and pause.get("risk_tier") == "high":
        return "cases:decide"
    return "cases:decide_routine"


def check_decision(p: Principal, pause: dict[str, Any], decision: dict[str, Any]) -> None:
    """Raise policy.PermissionDenied (403) or DecisionError (409) if `p` may not give `decision`."""
    d = decision.get("decision")
    if d not in ("approve", "reject", "more_info"):
        raise DecisionError("decision must be approve, reject or more_info")
    # Permission first, so a user who may not decide learns nothing about the pause.
    policy.require(p, required_permission(pause, d))
    reason = (decision.get("reason") or "").strip()
    if d in NEEDS_REASON and not reason:
        raise DecisionError(f"a reason is required for {d}")
    if d == "approve" and pause.get("recommendation") == "close_false_positive" and not reason:
        raise DecisionError("a reason is required to close a case as a false positive")
    if d == "more_info" and pause.get("more_info_used", 0) >= MAX_MORE_INFO:
        raise DecisionError("more information was already requested once; approve or reject")
    if pause.get("stage") == "mlro" and p.user_id == pause.get("maker"):
        raise policy.PermissionDenied(
            "four-eyes rule: the SAR draft must be checked by a different person from the maker"
        )


__all__ = ["DecisionError", "MAX_MORE_INFO", "check_decision", "required_permission"]
