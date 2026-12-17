"""Day 6: XGBoost risk model with SHAP, model card, and SAR-style reports (mock LLM, no API key)."""

from __future__ import annotations

import dataclasses
import json
from pathlib import Path

import numpy as np
import pytest

from fincrime.audit.log import verify_chain
from fincrime.case.state import DeterministicFindings, ScreeningHit
from fincrime.config import get_settings
from fincrime.db.models import AuditLog
from fincrime.orchestrator import run_case
from fincrime.risk import model as risk_model
from fincrime.risk.features import FEATURES, build_features
from fincrime.services import risk as risk_service
from fincrime.services.preprocess import preprocess
from tests.helpers import principal
from tests.test_orchestrator import FINISH, _ctx, _g, specialist_llms, supervisor_llm


@pytest.fixture(scope="module")
def features(env):
    from fincrime.db.session import session_scope

    for db in session_scope(get_settings().db_url()):
        return build_features(db)


@pytest.fixture(scope="module")
def trained(env, tmp_path_factory):
    """Train once (fixed parameters, no grid) into a private folder; other test modules keep the
    heuristic fallback because they never point RISK_MODEL_DIR at it."""
    from fincrime.db.session import session_scope
    from fincrime.risk import pipeline

    out = tmp_path_factory.mktemp("models")
    for db in session_scope(get_settings().db_url()):
        meta = pipeline.run(db, "small", tune=False, out_dir=out, data_dir=env / "small")
    return out, meta


@pytest.fixture
def use_model(trained, monkeypatch):
    monkeypatch.setenv("RISK_MODEL_DIR", str(trained[0]))
    get_settings.cache_clear()
    risk_model.load.cache_clear()
    yield risk_model.load()
    monkeypatch.delenv("RISK_MODEL_DIR")
    get_settings.cache_clear()
    risk_model.load.cache_clear()


# ----------------------------------------------------------------------------- features (6.1, 6.2)
def test_features_cover_three_families_without_protected_attributes(features):
    df = features.df
    assert set(FEATURES) <= set(df.columns)
    assert not {"nationality", "residence_country"} & set(FEATURES)  # fairness: not model inputs
    assert {"turnover_vs_expected", "low_income_occupation", "in_money_cycle"} <= set(FEATURES)
    assert df["label"].sum() > 10 and df["label"].mean() < 0.05
    patterns = set(df.loc[df["label"] == 1, "pattern"])
    assert len(patterns) >= 7
    assert df[FEATURES].isna().sum().sum() == 0


def test_single_case_features_match_training_rows(features, db):
    """Training and scoring use the same code path, so a row rebuilt for one account and month must
    equal the row in the training frame (graph features use the whole bank's month)."""
    acc, month = features.df[features.df["label"] == 1].index[0]
    one = build_features(db, months=[month], account_ids=[acc]).df
    assert list(one.index) == [(acc, month)]
    np.testing.assert_allclose(
        one[FEATURES].astype(float).to_numpy(),
        features.df.loc[[(acc, month)], FEATURES].astype(float).to_numpy(),
    )


# ----------------------------------------------------------------------------- training (6.3-6.6)
def test_training_writes_versioned_model_with_metrics(trained):
    out, meta = trained
    path = Path(meta["path"])
    assert (out / "current.txt").read_text() == meta["version"] and meta["version"].startswith("xgb-small-")
    for f in ("model.json", "meta.json", "shap_global.png", "model_card.md"):
        assert (path / f).exists(), f
    split = meta["split"]
    assert max(split["train_months"]) < min(split["test_months"]) == risk_model.TEST_START  # time-based
    assert meta["test"]["positives"] > 0 and meta["test"]["auc_pr"] > 0.8
    assert 0 <= meta["test"]["recall_at_1pct_fpr"] <= 1
    assert meta["thresholds"]["high"] >= meta["thresholds"]["medium"]
    assert len(meta["shap_global"]) == len(FEATURES)
    assert meta["golden_cases"]["all"]["pattern_recall"] >= 0.9  # docs/07: planted-pattern recall >= 0.9
    assert "golden_cases_oos" in meta and meta["fairness"]["nationality"]


def test_model_card_has_required_sections(trained):
    card = (Path(trained[1]["path"]) / "model_card.md").read_text(encoding="utf-8")
    for heading in (
        "Overview",
        "Data and label",
        "Features",
        "Training and tuning",
        "Performance",
        "Score and tiers",
        "Explainability (SHAP)",
        "Fairness check",
        "Limitations",
        "Monitoring and change control",
    ):
        assert heading in card, heading
    assert trained[1]["version"] in card


def test_shap_values_add_up_to_the_prediction(use_model, features):
    rows = features.df.iloc[:50]
    contrib = use_model.contributions(rows)
    p = use_model.predict(rows)
    np.testing.assert_allclose(contrib.sum(axis=1), np.log(p / (1 - p)), rtol=1e-3, atol=1e-3)


# ----------------------------------------------------------------------------- case scoring (6.5)
def test_preprocess_scores_cases_with_the_model(use_model, db, golden, users):
    p = principal(users["USR-004"])
    g = _g(golden, "layering_shell")
    case = preprocess(db, p, g["case_id"])
    r = case.risk
    assert r.model_version == use_model.version
    assert r.tier in ("medium", "high") and 0 <= r.score <= 100
    assert r.scored_account_id in case.account_ids and r.scored_month
    assert 1 <= len(r.shap_factors) <= 5 and all(f.feature in FEATURES for f in r.shap_factors)
    assert r.top_factors[0].startswith(("+", "-"))


def test_sanctions_match_forces_high_tier(use_model, features):
    rows = features.df[features.df["label"] == 0].iloc[[0]]
    det = DeterministicFindings(
        screening_hits=[
            ScreeningHit(
                screened_name="x",
                screened_id="CUS-000001",
                entry_id="WL-00001",
                list_type="sanctions",
                matched_name="x",
                score=99,
            )
        ]
    )
    plain = risk_service.score_frame(use_model, rows)
    forced = risk_service.score_frame(use_model, rows, det)
    assert plain.tier == "low" and plain.override is None
    assert forced.tier == "high" and "sanctions" in forced.override and "sanctions" in forced.top_factors[0]


def test_heuristic_fallback_without_a_model(db, golden, users, tmp_path, monkeypatch):
    monkeypatch.setenv("RISK_MODEL_DIR", str(tmp_path))
    get_settings.cache_clear()
    risk_model.load.cache_clear()
    case = preprocess(db, principal(users["USR-004"]), golden[0]["case_id"])
    assert case.risk.model_version == risk_service.HEURISTIC_VERSION and not case.risk.shap_factors
    monkeypatch.delenv("RISK_MODEL_DIR")
    get_settings.cache_clear()
    risk_model.load.cache_clear()


def test_get_risk_score_tool_returns_shap_factors(use_model, db, golden, users):
    from fincrime.tools.registry import NoArgs, ToolContext, get_risk_score

    p = principal(users["USR-004"])
    case = preprocess(db, p, _g(golden, "pass_through")["case_id"])
    out = get_risk_score(ToolContext(db=db, principal=p, case=case, agent="compliance_reporting"), NoArgs())
    assert out["shap_factors"] and "how_to_read" in out and "thresholds" not in out


# ----------------------------------------------------------------------------- reports (6.7, 6.8)
@pytest.fixture
def finished_case(use_model, db, golden, users):
    g = _g(golden, "pass_through")
    pre = preprocess(db, principal(users["USR-004"]), g["case_id"])
    llms = specialist_llms(pre, g, "pass_through", "draft_sar")
    llms["supervisor"] = supervisor_llm([{"next": ["investigator"], "reason": "pass-through"}, FINISH])
    res = run_case(g["case_id"], _ctx(users, llms), fresh=True)
    assert res.awaiting_approval
    return res.case


def test_report_has_narrative_evidence_and_citations(finished_case, db, users):
    from fincrime.reports.render import to_markdown, to_pdf
    from fincrime.reports.sar import build_report

    rep = build_report(db, principal(users["USR-004"]), finished_case)
    assert rep.is_draft and rep.recommendation == "draft_sar" and "tipping-off" in rep.banner
    assert all(rep.narrative[k] for k in ("who", "what", "when", "where", "why", "how"))
    kinds = {e.kind for e in rep.evidence}
    assert {"transaction", "customer"} <= kinds
    txn = next(e for e in rep.evidence if e.kind == "transaction")
    assert "USD" in txn.details and txn.source
    assert rep.citations and rep.citations[0].ref.startswith("DOC-") and rep.citations[0].title
    assert rep.risk and rep.risk.shap_factors

    md = to_markdown(rep)
    for part in (
        "# Suspicious Activity Report (DRAFT)",
        "**WHO.**",
        "**HOW.**",
        "## 6. Evidence",
        "## 7. Citations",
        "SHAP",
        rep.citations[0].ref,
        "tipping-off",
    ):
        assert part in md, part
    pdf = to_pdf(rep)
    assert pdf[:5] == b"%PDF-" and len(pdf) > 5000


def test_report_masks_names_without_pii_access(finished_case, db, users):
    from fincrime.db.models import Customer
    from fincrime.reports.render import to_markdown
    from fincrime.reports.sar import build_report

    p = dataclasses.replace(principal(users["USR-004"]), pii_access=False)
    full = db.get(Customer, finished_case.subject_customer_ids[0]).full_name
    md = to_markdown(build_report(db, p, finished_case))
    assert full not in md and "*" in md


def test_report_api_formats_and_access(finished_case, client, auth, db):
    cid = finished_case.case_id
    r = client.get(f"/cases/{cid}/report?format=pdf", headers=auth("USR-004"))
    assert r.status_code == 200 and r.headers["content-type"] == "application/pdf"
    assert r.content[:5] == b"%PDF-" and r.headers["x-report-id"].startswith(f"RPT-{cid}")
    r = client.get(f"/cases/{cid}/report?format=md", headers=auth("USR-004"))
    assert r.status_code == 200 and "5W+H" in r.text
    body = client.get(f"/cases/{cid}/report", headers=auth("USR-004")).json()
    assert body["case_id"] == cid and body["evidence"]
    risk = client.get(f"/cases/{cid}/risk", headers=auth("USR-004")).json()
    assert risk["tier"] in ("low", "medium", "high") and "shap_factors" in risk
    assert client.get(f"/cases/{cid}/report", headers=auth("USR-006")).status_code == 403  # admin
    assert client.get(f"/cases/{cid}/report?format=docx", headers=auth("USR-004")).status_code == 422
    db.expire_all()
    actions = [a.action for a in db.query(AuditLog).filter_by(case_id=cid)]
    assert "export_report" in actions
    assert verify_chain(db)[0]


def test_report_before_agents_run_uses_deterministic_findings(use_model, db, golden, users, tmp_path):
    from fincrime.reports.render import write
    from fincrime.reports.sar import build_report

    p = principal(users["USR-004"])
    case = preprocess(db, p, _g(golden, "structuring")["case_id"])
    rep = build_report(db, p, case)
    assert rep.recommendation is None and "Not drafted yet" in rep.narrative["who"]
    paths = write(rep, tmp_path, ("md", "pdf", "json"))
    assert [x.suffix for x in paths] == [".md", ".pdf", ".json"]
    assert json.loads(paths[2].read_text())["case_id"] == case.case_id
