"""Interim risk score (heuristic). Replaced by the XGBoost model with SHAP explanations on Day 6.

Kept deliberately simple and explainable: each factor adds points, capped at 100.
"""

from __future__ import annotations

from fincrime.case.state import DeterministicFindings, RiskScore

MODEL_VERSION = "heuristic-0.1 (replaced by XGBoost on Day 6)"
SEVERITY_POINTS = {"high": 25, "medium": 12, "low": 4}


def score(d: DeterministicFindings) -> RiskScore:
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
        model_version=MODEL_VERSION,
        top_factors=[f for _, f in sorted(factors, key=lambda x: -x[0])[:5]],
    )
