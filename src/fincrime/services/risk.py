"""Case risk score: the XGBoost model with SHAP explanations (Day 6, decision D18).

A case is scored on its subjects' accounts in the month of its alerts and the month before; the
highest-scoring account-month is the case score, explained by its exact TreeSHAP contributions.
Policy override: a sanctions screening match always makes the tier high.

If no trained model exists (`uv run fincrime train-risk`), the Day 3 heuristic is used instead and the
model_version says so.
"""

from __future__ import annotations

from datetime import datetime

import numpy as np
import pandas as pd
from sqlalchemy import select
from sqlalchemy.orm import Session

from fincrime.case.state import DeterministicFindings, RiskFactor, RiskScore
from fincrime.db.models import Alert
from fincrime.risk import model as risk_model
from fincrime.risk.features import FEATURE_DESCRIPTIONS, FEATURES, build_features, month_of

HEURISTIC_VERSION = "heuristic-0.1 (fallback: no trained model)"
SEVERITY_POINTS = {"high": 25, "medium": 12, "low": 4}
TIER_ORDER = {"low": 0, "medium": 1, "high": 2}


def case_months(db: Session, alert_ids: list[str]) -> list[str]:
    times: list[datetime] = list(db.scalars(select(Alert.triggered_at).where(Alert.alert_id.in_(alert_ids))))
    months: set[str] = set()
    for t in times:
        p = pd.Period(month_of(t), "M")
        months |= {str(p), str(p - 1)}
    return sorted(months)


def _fmt(v: float) -> str:
    return f"{v:,.0f}" if abs(v) >= 100 else f"{v:.2f}".rstrip("0").rstrip(".")


def explain_row(m: risk_model.LoadedModel, row: pd.DataFrame, top: int = 5) -> list[RiskFactor]:
    contrib = m.contributions(row)[0]
    order = np.argsort(-np.abs(contrib[:-1]))[:top]
    return [
        RiskFactor(
            feature=FEATURES[i],
            value=float(row.iloc[0][FEATURES[i]]),
            shap=round(float(contrib[i]), 4),
            description=FEATURE_DESCRIPTIONS[FEATURES[i]],
        )
        for i in order
        if abs(contrib[i]) > 1e-6
    ]


def score_frame(
    m: risk_model.LoadedModel, rows: pd.DataFrame, det: DeterministicFindings | None = None
) -> RiskScore | None:
    """Score the candidate account-month rows of one case; the highest one becomes the case score."""
    if rows.empty:
        return None
    p = m.predict(rows)
    best = int(np.argmax(p))
    prob = float(p[best])
    tier = m.tier(prob)
    acc, month = rows.index[best]
    factors = explain_row(m, rows.iloc[[best]])
    override = None
    sanc = [h for h in (det.screening_hits if det else []) if h.list_type == "sanctions"]
    if sanc and tier != "high":
        override = f"sanctions match {sanc[0].entry_id}: tier raised to high by policy"
        tier = "high"
    top = [
        f"{'+' if f.shap > 0 else '-'}{abs(f.shap):.2f} {f.feature} = {_fmt(f.value)} ({f.description})"
        for f in factors
    ]
    if override:
        top.insert(0, override)
    return RiskScore(
        score=round(prob * 100, 1),
        tier=tier,
        model_version=m.version,
        top_factors=top,
        probability=prob,
        scored_account_id=acc,
        scored_month=month,
        shap_base_value=float(m.contributions(rows.iloc[[best]])[0][-1]),
        shap_factors=factors,
        override=override,
        thresholds=m.thresholds,
    )


def score(
    det: DeterministicFindings,
    db: Session | None = None,
    account_ids: list[str] | None = None,
    alert_ids: list[str] | None = None,
) -> RiskScore:
    m = risk_model.load() if db is not None else None
    if m is not None and account_ids:
        months = case_months(db, alert_ids or [])
        if months:
            ff = build_features(db, months=months, account_ids=account_ids)
            result = score_frame(m, ff.df, det)
            if result is not None:
                return result
    return heuristic(det)


def heuristic(d: DeterministicFindings) -> RiskScore:
    """Day 3 interim score: each factor adds points, capped at 100."""
    points = 0.0
    factors: list[tuple[float, str]] = []
    for rule in {h.rule_id: h for h in d.rule_hits}.values():
        pts = SEVERITY_POINTS.get(rule.severity, 8)
        points += pts
        factors.append((pts, f"{rule.rule_id}: {rule.description}"))
    sanc = [h for h in d.screening_hits if h.list_type == "sanctions"]
    pep = [h for h in d.screening_hits if h.list_type == "pep"]
    if sanc:
        points += 40
        factors.append((40, f"sanctions match {sanc[0].entry_id} (score {sanc[0].score:.0f})"))
    if pep:
        points += 20
        factors.append((20, f"PEP match {pep[0].entry_id}"))
    cycles = sum(len(g.cycles) for g in d.graph)
    if cycles:
        points += 20
        factors.append((20, f"{cycles} money-flow cycle(s) involving the subject"))
    paths = sum(len(g.risk_paths) for g in d.graph)
    if paths:
        points += 10
        factors.append((10, f"{paths} path(s) to high-risk entities"))
    if d.kyc_gaps:
        points += 5 * min(len(d.kyc_gaps), 3)
        factors.append((5, f"KYC gaps: {'; '.join(d.kyc_gaps[:3])}"))
    total = min(100.0, points)
    tier = "high" if total >= 60 else "medium" if total >= 30 else "low"
    return RiskScore(
        score=total,
        tier=tier,
        model_version=HEURISTIC_VERSION,
        top_factors=[f for _, f in sorted(factors, key=lambda x: -x[0])[:5]],
    )
