"""Feature engineering for the XGBoost risk model (checklist 6.1, decision D18).

One row per account per calendar month. Three feature families:
- transaction behaviour in the month (volumes, cash, near-threshold deposits, pass-through, geography,
  counterparties, activity against the declared profile and the account's own history);
- KYC and customer attributes (segment, ages, PEP, verification, review status, low-income occupation);
- graph features (sanctioned/PEP/offshore counterparties, money-flow cycles in the month's graph,
  relationship links such as shared devices).

Nationality and residence country are deliberately NOT features: they are kept in the frame only for
the fairness check in the model card (docs/08_governance.md 8.3).

The same function builds the training set and the features for a single case, so training and
scoring can never drift apart.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date, datetime

import networkx as nx
import numpy as np
import pandas as pd
from sqlalchemy import select
from sqlalchemy.orm import Session

from fincrime.config import get_settings
from fincrime.db.models import (
    Account,
    Alert,
    Counterparty,
    Customer,
    CustomerRelationship,
    KYCProfile,
    Transaction,
)
from fincrime.services.graph import OFFSHORE
from fincrime.services.screening import screen

LOW_INCOME_OCCUPATIONS = ("student", "unemployed", "retired", "homemaker", "carer")
SEGMENTS = ["retail", "sme", "corporate", "private_banking"]
RISK_RATING = {"low": 0, "medium": 1, "high": 2}

# Column order is part of the model contract (saved with the model).
FEATURES: list[str] = [
    # transaction behaviour
    "n_txn",
    "n_in",
    "n_out",
    "vol_in_usd",
    "vol_out_usd",
    "max_txn_usd",
    "out_in_ratio",
    "pass_through_48h_share",
    "cash_in_share",
    "n_cash_in",
    "n_near_threshold_cash",
    "n_wire",
    "n_crypto",
    "foreign_share",
    "n_high_risk_geo",
    "n_offshore",
    "n_round_amounts",
    "n_in_counterparties",
    "n_out_counterparties",
    "n_small_in_senders",
    "turnover_vs_expected",
    "txn_count_vs_prior",
    "days_dormant_before",
    # KYC and customer
    "is_business",
    "segment_code",
    "risk_rating_code",
    "is_pep",
    "id_verified",
    "kyc_review_overdue",
    "low_income_occupation",
    "no_ubo_recorded",
    "account_age_days",
    "company_age_days",
    # graph
    "n_sanctioned_cpt",
    "n_pep_cpt",
    "in_money_cycle",
    "n_relationship_links",
    "shares_device",
]

FEATURE_GROUPS = {
    "transaction": FEATURES[:23],
    "kyc": FEATURES[23:33],
    "graph": FEATURES[33:],
}

FEATURE_DESCRIPTIONS = {
    "n_txn": "number of transactions in the month",
    "n_in": "inbound transactions",
    "n_out": "outbound transactions",
    "vol_in_usd": "inbound volume (USD)",
    "vol_out_usd": "outbound volume (USD)",
    "max_txn_usd": "largest single transaction (USD)",
    "out_in_ratio": "outbound / inbound volume",
    "pass_through_48h_share": "share of inbound money sent on within 48 hours",
    "cash_in_share": "cash share of inbound volume",
    "n_cash_in": "cash deposits",
    "n_near_threshold_cash": "cash deposits at 90-99% of the reporting threshold",
    "n_wire": "wire transfers",
    "n_crypto": "crypto-exchange transactions",
    "foreign_share": "share of transactions in another country",
    "n_high_risk_geo": "transactions with high-risk jurisdictions",
    "n_offshore": "transactions with offshore centres",
    "n_round_amounts": "round-thousand payments of 1,000+",
    "n_in_counterparties": "distinct senders",
    "n_out_counterparties": "distinct recipients",
    "n_small_in_senders": "distinct senders of small (<1,000 USD) inbound payments",
    "turnover_vs_expected": "turnover / declared expected monthly volume",
    "txn_count_vs_prior": "transactions vs the account's average of the 3 previous months",
    "days_dormant_before": "days without activity before the month's first transaction",
    "is_business": "business customer",
    "segment_code": "segment (retail, sme, corporate, private banking)",
    "risk_rating_code": "onboarding risk rating",
    "is_pep": "customer is a PEP",
    "id_verified": "identity verified",
    "kyc_review_overdue": "KYC review overdue",
    "low_income_occupation": "low-income occupation (student, unemployed, ...)",
    "no_ubo_recorded": "business with no beneficial owner recorded",
    "account_age_days": "account age at month end (days)",
    "company_age_days": "company age at month end (days)",
    "n_sanctioned_cpt": "transactions with sanctions-matched counterparties",
    "n_pep_cpt": "transactions with PEP-matched counterparties",
    "in_money_cycle": "account is in a money-flow cycle in the month",
    "n_relationship_links": "director / UBO / shared address / shared device links",
    "shares_device": "shares a device with another customer",
}


@dataclass
class FeatureFrame:
    """Features plus the columns needed for labels, splits and fairness (never fed to the model)."""

    df: pd.DataFrame  # index: (account_id, month); columns: FEATURES + meta
    # alert id -> (alert month, account-months a case built on that alert is scored on)
    alert_rows: dict[str, tuple[str, list[tuple[str, str]]]] = field(default_factory=dict)

    @property
    def X(self) -> pd.DataFrame:  # noqa: N802
        return self.df[FEATURES].astype(float)


def _month_end(m: pd.Period) -> datetime:
    return m.end_time.to_pydatetime().replace(microsecond=0)


def _load_transactions(db: Session, months: list[str] | None) -> pd.DataFrame:
    q = select(
        Transaction.txn_id,
        Transaction.account_id,
        Transaction.counterparty_id,
        Transaction.timestamp,
        Transaction.direction,
        Transaction.amount,
        Transaction.amount_usd,
        Transaction.channel,
        Transaction.country,
        Transaction.pattern_label,
    )
    if months:
        # 6 months of history before the first month for the "vs prior" and dormancy features
        lo = (pd.Period(min(months), "M") - 6).start_time.to_pydatetime()
        hi = pd.Period(max(months), "M").end_time.to_pydatetime()
        q = q.where(Transaction.timestamp >= lo, Transaction.timestamp <= hi)
    rows = db.execute(q).all()
    df = pd.DataFrame(rows, columns=[c.key for c in q.selected_columns])
    df["timestamp"] = pd.to_datetime(df["timestamp"])
    df["month"] = df["timestamp"].dt.to_period("M")
    return df


def _counterparty_flags(db: Session) -> pd.DataFrame:
    cpts = db.scalars(select(Counterparty)).all()
    ext = [(c.counterparty_id, c.name) for c in cpts if not c.is_internal]
    sanc = {h.screened_id for h in screen(db, ext, list_type="sanctions")}
    pep = {h.screened_id for h in screen(db, ext, list_type="pep")}
    s = get_settings()
    return pd.DataFrame(
        [
            {
                "counterparty_id": c.counterparty_id,
                "cpt_country": c.country,
                "cpt_internal": c.is_internal,
                "cpt_linked_account": c.linked_account_id,
                "cpt_sanctioned": c.counterparty_id in sanc,
                "cpt_pep": c.counterparty_id in pep,
                "cpt_high_risk": c.country in s.high_risk_countries,
                "cpt_offshore": c.country in OFFSHORE,
            }
            for c in cpts
        ]
    ).set_index("counterparty_id")


def _cycle_accounts(month_txns: pd.DataFrame, cpt: pd.DataFrame) -> set[str]:
    """Accounts in a money-flow cycle (strongly connected component of size > 1) for one month.

    External counterparties are nodes too, so A -> X -> A (round-tripping through an outside company)
    counts as a cycle, as does A -> B -> C -> A between our own accounts.
    """
    g = nx.DiGraph()
    linked = cpt["cpt_linked_account"]
    internal = cpt["cpt_internal"]
    for acc, cid, direction in month_txns[["account_id", "counterparty_id", "direction"]].itertuples(
        index=False
    ):
        other = linked.get(cid) if internal.get(cid) and linked.get(cid) else cid
        if direction == "out":
            g.add_edge(acc, other)
        else:
            g.add_edge(other, acc)
    out: set[str] = set()
    for comp in nx.strongly_connected_components(g):
        if len(comp) > 1:
            out |= {n for n in comp if str(n).startswith("ACC-")}
    return out


def build_features(
    db: Session, months: list[str] | None = None, account_ids: list[str] | None = None
) -> FeatureFrame:
    """Feature rows for every active account-month (optionally only some months / accounts).

    `months` are 'YYYY-MM' strings. The graph features always use the whole bank's transactions for
    the month, so a single case is scored exactly as it would be in the training set.
    """
    s = get_settings()
    threshold = s.cash_threshold_usd
    hr = set(s.high_risk_countries)
    tx = _load_transactions(db, months)
    cpt = _counterparty_flags(db)
    tx = tx.join(cpt, on="counterparty_id")

    accts = pd.DataFrame(
        [
            {
                "account_id": a.account_id,
                "customer_id": a.customer_id,
                "opened_date": a.opened_date,
                "branch_country": a.branch_country,
                "expected_monthly_volume": a.expected_monthly_volume,
            }
            for a in db.scalars(select(Account))
        ]
    ).set_index("account_id")
    custs = {c.customer_id: c for c in db.scalars(select(Customer))}
    kyc = {k.customer_id: k for k in db.scalars(select(KYCProfile))}
    links: dict[str, int] = {}
    device: set[str] = set()
    for r in db.scalars(select(CustomerRelationship)):
        for cid in (r.from_customer_id, r.to_customer_id):
            links[cid] = links.get(cid, 0) + 1
            if r.relationship_type == "shares_device":
                device.add(cid)

    # alerted account-months (alert month and the month before, all accounts of the alerted customer):
    # a meta column for hard-negative weighting and threshold calibration, never a model input
    alerted: set[tuple[str, pd.Period]] = set()
    alert_rows: dict[str, tuple[str, list[tuple[str, str]]]] = {}
    acc_by_cust = accts.reset_index().groupby("customer_id")["account_id"].apply(list).to_dict()
    for aid, cid, t in db.execute(select(Alert.alert_id, Alert.customer_id, Alert.triggered_at)).all():
        p = pd.Period(month_of(t), "M")
        keys = [(acc, m) for acc in acc_by_cust.get(cid, []) for m in (p, p - 1)]
        alerted |= set(keys)
        alert_rows[aid] = (str(p), [(a, str(m)) for a, m in keys])

    tx = tx.join(accts[["branch_country"]], on="account_id")
    tx = tx.sort_values(["account_id", "timestamp"])
    tx["prev_ts"] = tx.groupby("account_id")["timestamp"].shift()
    wanted_months = {pd.Period(m, "M") for m in months} if months else set(tx["month"].unique())
    cycles = {m: _cycle_accounts(tx[tx["month"] == m], cpt) for m in wanted_months}

    # monthly counts per account, for the "vs prior 3 months" feature
    counts = tx.groupby(["account_id", "month"]).size()

    # vectorised per-transaction flags, then one groupby
    is_in = tx["direction"] == "in"
    cash_in = is_in & (tx["channel"] == "cash")
    t = pd.DataFrame(
        {
            "account_id": tx["account_id"],
            "month": tx["month"],
            "one": 1,
            "in": is_in.astype(int),
            "out": (~is_in).astype(int),
            "amt_in": tx["amount_usd"].where(is_in, 0.0),
            "amt_out": tx["amount_usd"].where(~is_in, 0.0),
            "amt": tx["amount_usd"],
            "cash_in": cash_in.astype(int),
            "cash_in_amt": tx["amount_usd"].where(cash_in, 0.0),
            "near_thr": (
                cash_in & (tx["amount_usd"] >= 0.9 * threshold) & (tx["amount_usd"] < threshold)
            ).astype(int),
            "wire": (tx["channel"] == "wire").astype(int),
            "crypto": (tx["channel"] == "crypto_exchange").astype(int),
            "foreign": (tx["country"] != tx["branch_country"]).astype(int),
            "hr": (tx["country"].isin(hr) | tx["cpt_high_risk"]).astype(int),
            "offshore": tx["cpt_offshore"].astype(int),
            "round": ((tx["amount"] >= 1000) & (tx["amount"] % 1000 == 0)).astype(int),
            "sanc": tx["cpt_sanctioned"].astype(int),
            "pep": tx["cpt_pep"].astype(int),
            "labelled": (tx["pattern_label"] != "none").astype(int),
            "cpt_in": tx["counterparty_id"].where(is_in),
            "cpt_out": tx["counterparty_id"].where(~is_in),
            "cpt_small_in": tx["counterparty_id"].where(is_in & (tx["amount_usd"] < 1000)),
        }
    )
    t = t[t["month"].isin(wanted_months)]
    if account_ids:
        t = t[t["account_id"].isin(account_ids)]
    keys = ["account_id", "month"]
    gb = t.groupby(keys, sort=True)
    agg = gb.agg(
        n_txn=("one", "sum"),
        n_in=("in", "sum"),
        n_out=("out", "sum"),
        vol_in_usd=("amt_in", "sum"),
        vol_out_usd=("amt_out", "sum"),
        max_txn_usd=("amt", "max"),
        n_cash_in=("cash_in", "sum"),
        cash_in_usd=("cash_in_amt", "sum"),
        n_near_threshold_cash=("near_thr", "sum"),
        n_wire=("wire", "sum"),
        n_crypto=("crypto", "sum"),
        foreign_share=("foreign", "mean"),
        n_high_risk_geo=("hr", "sum"),
        n_offshore=("offshore", "sum"),
        n_round_amounts=("round", "sum"),
        n_sanctioned_cpt=("sanc", "sum"),
        n_pep_cpt=("pep", "sum"),
        label=("labelled", "max"),
        n_in_counterparties=("cpt_in", "nunique"),
        n_out_counterparties=("cpt_out", "nunique"),
        n_small_in_senders=("cpt_small_in", "nunique"),
    )
    sub = tx.loc[t.index]
    first = sub.groupby(keys, sort=True).first()  # earliest txn in the month (tx is time-sorted)
    patterns = sub[sub["pattern_label"] != "none"].groupby(keys)["pattern_label"].first()

    # pass-through within 48h: numpy per group (inbound amounts matched by later outbound payments)
    ts = sub["timestamp"].to_numpy()
    amt = sub["amount_usd"].to_numpy()
    inb = (sub["direction"] == "in").to_numpy()
    h48 = np.timedelta64(48, "h")
    pass_through = {}
    for key, idx in sub.groupby(keys, sort=True).indices.items():
        i_in, i_out = idx[inb[idx]], idx[~inb[idx]]
        if len(i_in) == 0 or len(i_out) == 0:
            pass_through[key] = 0.0
            continue
        fwd = 0.0
        for i in i_in:
            m = (ts[i_out] >= ts[i]) & (ts[i_out] <= ts[i] + h48)
            fwd += min(amt[i], amt[i_out][m].sum())
        pass_through[key] = float(min(1.0, fwd / max(amt[i_in].sum(), 1e-9)))

    rows = []
    for (acc, month), r in agg.iterrows():
        a = accts.loc[acc]
        cid = a["customer_id"]
        c = custs[cid]
        k = kyc.get(cid)
        end = _month_end(month)
        expected = float(a["expected_monthly_volume"]) or 1.0
        prior_mean = float(np.mean([counts.get((acc, month - j), 0) for j in (1, 2, 3)]))
        f = first.loc[(acc, month)]
        gap_before = f["timestamp"] - f["prev_ts"]
        vol_in, vol_out = float(r["vol_in_usd"]), float(r["vol_out_usd"])
        rows.append(
            {
                "account_id": acc,
                "month": str(month),
                "customer_id": cid,
                "label": int(r["label"]),
                "alerted": int((acc, month) in alerted),
                "pattern": patterns.get((acc, month), "none"),
                "nationality": c.nationality,
                "residence_country": c.residence_country,
                "segment": c.segment,
                **{col: float(r[col]) for col in agg.columns if col in FEATURES},
                "out_in_ratio": vol_out / vol_in if vol_in else (10.0 if vol_out else 0.0),
                "pass_through_48h_share": pass_through[(acc, month)],
                "cash_in_share": float(r["cash_in_usd"]) / vol_in if vol_in else 0.0,
                "turnover_vs_expected": (vol_in + vol_out) / expected,
                "txn_count_vs_prior": float(r["n_txn"]) / prior_mean if prior_mean else float(r["n_txn"]),
                "days_dormant_before": float(gap_before.days) if pd.notna(gap_before) else -1.0,
                "is_business": int(c.customer_type == "business"),
                "segment_code": SEGMENTS.index(c.segment) if c.segment in SEGMENTS else -1,
                "risk_rating_code": RISK_RATING.get(c.risk_rating, 1),
                "is_pep": int(c.is_pep),
                "id_verified": int(bool(k and k.id_verified)),
                "kyc_review_overdue": int(bool(k and k.next_review_due < end.date())),
                "low_income_occupation": int(any(w in c.occupation.lower() for w in LOW_INCOME_OCCUPATIONS)),
                "no_ubo_recorded": int(c.customer_type == "business" and not (k and k.ubo_ids)),
                "account_age_days": float((end.date() - a["opened_date"]).days),
                "company_age_days": (
                    float((end.date() - c.incorporation_date).days) if c.incorporation_date else -1.0
                ),
                "in_money_cycle": int(acc in cycles[month]),
                "n_relationship_links": links.get(cid, 0),
                "shares_device": int(cid in device),
            }
        )
    df = pd.DataFrame(rows)
    if df.empty:
        df = pd.DataFrame(columns=["account_id", "month", *FEATURES])
    return FeatureFrame(df.set_index(["account_id", "month"]), alert_rows)


def month_of(d: date | datetime) -> str:
    return f"{d.year:04d}-{d.month:02d}"
