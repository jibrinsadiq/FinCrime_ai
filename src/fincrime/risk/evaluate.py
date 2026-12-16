"""Case-level evaluation of the risk model on the golden cases (docs/07_evaluation.md, detection layer).

Each golden case is scored exactly as the orchestrator scores it (subjects' accounts, alert month and
the month before, highest account-month wins, sanctions override). Target: planted-pattern recall
(tier medium or high) >= 0.9.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pandas as pd
from sqlalchemy import select
from sqlalchemy.orm import Session

from fincrime.db.models import Account
from fincrime.risk.features import FeatureFrame
from fincrime.risk.model import TEST_START, LoadedModel
from fincrime.services import risk as risk_service
from fincrime.services.screening import screen

TIER_ORDER = {"low": 0, "medium": 1, "high": 2}


def load_golden(data_dir: Path) -> list[dict[str, Any]]:
    path = data_dir / "golden_cases.jsonl"
    if not path.exists():
        return []
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]


def evaluate_cases(
    db: Session,
    ff: FeatureFrame,
    m: LoadedModel,
    golden: list[dict[str, Any]],
    probs: pd.Series | None = None,
) -> dict[str, Any]:
    """Score every golden case. With `probs` (out-of-sample predictions per account-month), those are
    used instead of the trained model's own predictions; tiers and the sanctions override are the same."""
    from fincrime.case.state import DeterministicFindings
    from fincrime.db.models import Customer

    rows_out = []
    for g in golden:
        accounts = list(
            db.scalars(select(Account.account_id).where(Account.customer_id.in_(g["subject_customer_ids"])))
        )
        months = risk_service.case_months(db, g["alert_ids"])
        idx = ff.df.index
        mask = idx.get_level_values("account_id").isin(accounts) & idx.get_level_values("month").isin(months)
        names = [
            (c.customer_id, c.full_name)
            for c in db.scalars(select(Customer).where(Customer.customer_id.in_(g["subject_customer_ids"])))
        ]
        det = DeterministicFindings(screening_hits=screen(db, names, list_type="sanctions"))
        if probs is None:
            r = risk_service.score_frame(m, ff.df[mask], det)
            tier, score, override = (r.tier, r.score, bool(r.override)) if r else ("low", 0.0, False)
        else:
            p = probs[mask].dropna()
            prob = float(p.max()) if len(p) else 0.0
            tier, score = m.tier(prob), round(prob * 100, 1)
            override = bool(det.screening_hits) and tier != "high"
            tier = "high" if override else tier
        rows_out.append(
            {
                "case_id": g["case_id"],
                "pattern": g["pattern"],
                "expected_tier": g["expected_risk_tier"],
                "tier": tier,
                "score": score,
                "test_period": bool(months) and max(months) >= TEST_START,
                "override": override,
            }
        )
    df = pd.DataFrame(rows_out)
    if df.empty:
        return {"cases": 0}

    def summary(d: pd.DataFrame) -> dict[str, Any]:
        pos, neg = d[d["pattern"] != "none"], d[d["pattern"] == "none"]
        flagged = d["tier"].map(TIER_ORDER) >= 1
        return {
            "cases": int(len(d)),
            "pattern_cases": int(len(pos)),
            "clean_cases": int(len(neg)),
            "pattern_recall": float(flagged[pos.index].mean()) if len(pos) else None,
            "clean_flag_rate": float(flagged[neg.index].mean()) if len(neg) else None,
            "tier_agreement": float((d["tier"] == d["expected_tier"]).mean()),
            "overrides": int(d["override"].sum()),
        }

    by_pattern = {
        p: {
            "cases": int(len(d)),
            "flagged": int((d["tier"].map(TIER_ORDER) >= 1).sum()),
            "tiers": d["tier"].value_counts().to_dict(),
        }
        for p, d in df.groupby("pattern")
    }
    return {
        "all": summary(df),
        "test_period": summary(df[df["test_period"]]),
        "by_pattern": by_pattern,
        "missed": df[(df["pattern"] != "none") & (df["tier"] == "low")]["case_id"].tolist(),
        "clean_flagged": df[(df["pattern"] == "none") & (df["tier"] != "low")]["case_id"].tolist(),
    }
