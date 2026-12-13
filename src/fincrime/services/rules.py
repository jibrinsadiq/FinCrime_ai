"""Typology rules engine for one account: the monitoring rules R1-R6 plus three extra indicators.

Deterministic and explainable; agents call it as the `run_typology_rules` tool.
"""

from __future__ import annotations

from collections import defaultdict
from datetime import timedelta
from statistics import median
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from fincrime.case.state import RuleHit
from fincrime.config import get_settings
from fincrime.data.alert_rules import SEVERITY, generate_alerts
from fincrime.db.models import Account, Counterparty, Transaction, WatchlistEntry

DESCRIPTIONS = {
    "R1_STRUCTURING": "3+ cash deposits at 90-99% of the reporting threshold within 14 days",
    "R2_PASS_THROUGH": "large inbound payment with 90%+ sent on within 48 hours",
    "R3_HIGH_RISK_GEO": "2+ transactions with high-risk jurisdictions within 30 days",
    "R4_WATCHLIST_MATCH": "counterparty name closely matches a sanctions list entry",
    "R5_PROFILE_DEVIATION": "monthly turnover above 4x the expected volume",
    "R6_FAN_IN_OUT": "5+ small inbound senders in 7 days, 80%+ forwarded",
    "X1_ROUND_AMOUNTS": "3+ round-thousand payments of 1,000+ within 30 days",
    "X2_VELOCITY_SPIKE": "a week with 3x the account's usual number of transactions (and 10+)",
    "X3_DORMANT_REACTIVATION": "90+ days without activity, then 20,000+ USD within 30 days",
}


def _rows(model_rows: list[Any], cols: list[str]) -> list[dict[str, Any]]:
    return [{c: getattr(r, c) for c in cols} for r in model_rows]


def run_rules(db: Session, account_id: str) -> list[RuleHit]:
    s = get_settings()
    acct = db.get(Account, account_id)
    if acct is None:
        return []
    txns = db.scalars(
        select(Transaction).where(Transaction.account_id == account_id).order_by(Transaction.timestamp)
    ).all()
    if not txns:
        return []
    tcols = [
        "txn_id",
        "account_id",
        "counterparty_id",
        "timestamp",
        "direction",
        "amount",
        "currency",
        "amount_usd",
        "channel",
        "country",
        "reference",
    ]
    cpt_ids = {t.counterparty_id for t in txns}
    tables = {
        "transactions": _rows(list(txns), tcols),
        "accounts": _rows([acct], ["account_id", "customer_id", "currency", "expected_monthly_volume"]),
        "counterparties": _rows(
            list(db.scalars(select(Counterparty).where(Counterparty.counterparty_id.in_(cpt_ids)))),
            ["counterparty_id", "name", "country", "is_internal"],
        ),
        "watchlist_entries": _rows(
            list(db.scalars(select(WatchlistEntry))), ["list_type", "name", "aliases"]
        ),
    }
    hits = [
        RuleHit(
            rule_id=a["rule_id"],
            account_id=account_id,
            description=DESCRIPTIONS[a["rule_id"]],
            txn_ids=a["txn_ids"],
            severity=a["severity"],
        )
        for a in generate_alerts(tables, s.cash_threshold_usd, s.high_risk_countries)
    ]
    hits += _extra_indicators(account_id, tables["transactions"])
    return hits


def _extra_indicators(account_id: str, txns: list[dict[str, Any]]) -> list[RuleHit]:
    hits: list[RuleHit] = []
    round_tx = [t for t in txns if t["amount"] >= 1000 and t["amount"] % 1000 == 0]
    for i, t in enumerate(round_tx):
        w = [x for x in round_tx[i:] if x["timestamp"] <= t["timestamp"] + timedelta(days=30)]
        if len(w) >= 3:
            hits.append(
                RuleHit(
                    rule_id="X1_ROUND_AMOUNTS",
                    account_id=account_id,
                    description=DESCRIPTIONS["X1_ROUND_AMOUNTS"],
                    txn_ids=[x["txn_id"] for x in w],
                    severity="low",
                )
            )
            break

    weeks: dict[tuple[int, int], list[dict[str, Any]]] = defaultdict(list)
    for t in txns:
        weeks[tuple(t["timestamp"].isocalendar()[:2])].append(t)
    if len(weeks) >= 4:
        usual = median(len(v) for v in weeks.values())
        for _wk, v in sorted(weeks.items()):
            if len(v) >= 10 and len(v) > 3 * usual:
                hits.append(
                    RuleHit(
                        rule_id="X2_VELOCITY_SPIKE",
                        account_id=account_id,
                        description=DESCRIPTIONS["X2_VELOCITY_SPIKE"],
                        txn_ids=[x["txn_id"] for x in v][:30],
                        severity="medium",
                    )
                )
                break

    for prev, cur in zip(txns, txns[1:], strict=False):
        if cur["timestamp"] - prev["timestamp"] >= timedelta(days=90):
            w = [
                x for x in txns if cur["timestamp"] <= x["timestamp"] <= cur["timestamp"] + timedelta(days=30)
            ]
            if sum(x["amount_usd"] for x in w) >= 20_000:
                hits.append(
                    RuleHit(
                        rule_id="X3_DORMANT_REACTIVATION",
                        account_id=account_id,
                        description=DESCRIPTIONS["X3_DORMANT_REACTIVATION"],
                        txn_ids=[x["txn_id"] for x in w][:30],
                        severity="medium",
                    )
                )
                break
    return hits


__all__ = ["run_rules", "DESCRIPTIONS", "SEVERITY"]
