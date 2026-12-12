"""Simple transaction-monitoring rules that turn transactions into alerts.

These mimic a bank's legacy rules engine: cheap, explainable and noisy. The Day 3 rules engine
reuses the same thresholds for the agents' typology tool.
"""

from __future__ import annotations

import re
from bisect import bisect_right
from collections import defaultdict
from datetime import timedelta
from difflib import SequenceMatcher
from typing import Any

SEVERITY = {
    "R1_STRUCTURING": "high",
    "R2_PASS_THROUGH": "high",
    "R3_HIGH_RISK_GEO": "medium",
    "R4_WATCHLIST_MATCH": "high",
    "R5_PROFILE_DEVIATION": "medium",
    "R6_FAN_IN_OUT": "high",
}
FX_TO_USD = {"GBP": 1.27, "EUR": 1.08, "USD": 1.0}
NAME_MATCH_THRESHOLD = 0.88


def normalise_name(name: str) -> str:
    name = re.sub(r"[^a-z0-9 ]", " ", name.lower())
    name = re.sub(r"\b(ltd|llc|l l c|plc|inc|co|limited)\b", " ", name)
    return " ".join(sorted(name.split()))


def name_similarity(a: str, b: str) -> float:
    return SequenceMatcher(None, normalise_name(a), normalise_name(b)).ratio()


def generate_alerts(
    t: dict[str, list[dict[str, Any]]], threshold_usd: float, high_risk: list[str]
) -> list[dict[str, Any]]:
    by_acct: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for x in t["transactions"]:
        by_acct[x["account_id"]].append(x)
    acct = {a["account_id"]: a for a in t["accounts"]}
    cpts = {c["counterparty_id"]: c for c in t["counterparties"]}
    sanction_names = [
        normalise_name(n)
        for w in t["watchlist_entries"]
        if w["list_type"] == "sanctions"
        for n in [w["name"], *w["aliases"]]
    ]
    sanction_tokens = [set(n.split()) for n in sanction_names]
    cpt_hit: dict[str, bool] = {}

    def watch_hit(cid: str) -> bool:
        if cid not in cpt_hit:
            c = cpts[cid]
            hit = False
            if not c["is_internal"]:
                name = normalise_name(c["name"])
                tokens = set(name.split())
                hit = any(
                    tokens & toks and SequenceMatcher(None, name, n).ratio() >= NAME_MATCH_THRESHOLD
                    for n, toks in zip(sanction_names, sanction_tokens, strict=True)
                )
            cpt_hit[cid] = hit
        return cpt_hit[cid]

    raw: list[tuple[str, str, list[dict[str, Any]]]] = []  # (rule, account, txns)
    for aid, txns in by_acct.items():
        txns.sort(key=lambda x: x["timestamp"])
        times = [x["timestamp"] for x in txns]

        def window(start_idx: int, days: float, txns=txns, times=times) -> list[dict[str, Any]]:
            end = times[start_idx] + timedelta(days=days)
            return txns[start_idx : bisect_right(times, end)]

        # R1 structuring: >=3 cash deposits just under the threshold within 14 days
        cash = [
            i
            for i, x in enumerate(txns)
            if x["channel"] == "cash"
            and x["direction"] == "in"
            and 0.9 * threshold_usd <= x["amount_usd"] < threshold_usd
        ]
        for i in cash:
            w = [
                x
                for x in window(i, 14)
                if x["channel"] == "cash"
                and x["direction"] == "in"
                and 0.9 * threshold_usd <= x["amount_usd"] < threshold_usd
            ]
            if len(w) >= 3:
                raw.append(("R1_STRUCTURING", aid, w))
                break

        # R2 pass-through: large inbound, >=90% sent out within 48 hours
        for i, x in enumerate(txns):
            if x["direction"] == "in" and x["amount_usd"] >= 20_000:
                outs = [y for y in window(i, 2) if y["direction"] == "out"]
                if sum(y["amount_usd"] for y in outs) >= 0.9 * x["amount_usd"]:
                    raw.append(("R2_PASS_THROUGH", aid, [x, *outs]))
                    break

        # R3 high-risk geography: >=2 transactions with high-risk countries within 30 days
        hr = [i for i, x in enumerate(txns) if x["country"] in high_risk]
        for i in hr:
            w = [x for x in window(i, 30) if x["country"] in high_risk]
            if len(w) >= 2:
                raw.append(("R3_HIGH_RISK_GEO", aid, w))
                break

        # R4 watchlist: counterparty name close to a sanctions list name or alias
        hits = [x for x in txns if watch_hit(x["counterparty_id"])]
        if hits:
            raw.append(("R4_WATCHLIST_MATCH", aid, hits))

        # R5 profile deviation: monthly turnover > 4x expected and > 10k USD
        a = acct[aid]
        expected_usd = a["expected_monthly_volume"] * FX_TO_USD[a["currency"]]
        months: dict[tuple[int, int], list[dict[str, Any]]] = defaultdict(list)
        for x in txns:
            months[(x["timestamp"].year, x["timestamp"].month)].append(x)
        for key in sorted(months):
            total = sum(x["amount_usd"] for x in months[key])
            if total > max(4 * expected_usd, 10_000):
                top = sorted(months[key], key=lambda x: -x["amount_usd"])[:10]
                raw.append(("R5_PROFILE_DEVIATION", aid, top))
                break

        # R6 fan-in/fan-out: >=5 distinct small inbound senders in 7 days, >=80% forwarded within 9 days
        ins = [i for i, x in enumerate(txns) if x["direction"] == "in"]
        for i in ins:
            w_in = [x for x in window(i, 7) if x["direction"] == "in"]
            senders = {x["counterparty_id"] for x in w_in}
            if len(senders) < 5:
                continue
            amounts = sorted(x["amount_usd"] for x in w_in)
            if amounts[len(amounts) // 2] >= 5_000:
                continue
            outs = [y for y in window(i, 9) if y["direction"] == "out"]
            if sum(y["amount_usd"] for y in outs) >= 0.8 * sum(amounts):
                raw.append(("R6_FAN_IN_OUT", aid, w_in + outs))
                break

    alerts = []
    raw.sort(key=lambda r: max(x["timestamp"] for x in r[2]))
    for n, (rule, aid, txns) in enumerate(raw, 1):
        alerts.append(
            dict(
                alert_id=f"ALT-{n:05d}",
                customer_id=acct[aid]["customer_id"],
                rule_id=rule,
                triggered_at=(max(x["timestamp"] for x in txns) + timedelta(days=1)).replace(microsecond=0),
                txn_ids=[x["txn_id"] for x in txns][:50],
                severity=SEVERITY[rule],
                status="open",
            )
        )
    return alerts


__all__ = ["generate_alerts", "name_similarity", "normalise_name"]
