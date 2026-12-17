"""XGBoost risk model: time-based split, tuning, metrics, SHAP, versioned save/load (checklist 6.2-6.5).

Decision D18:
- unit = account-month, label = the month holds a planted-pattern transaction (ground truth that is
  never shown to agents or the API);
- train on months before TEST_START, test on TEST_START onwards (no shuffling across time);
- tuning by expanding-window time-series CV inside the training months only;
- SHAP values from XGBoost's exact TreeSHAP (`pred_contribs=True`), so no extra dependency;
- alerted negatives (clean account-months that still raised an alert) are hard negatives with weight
  HARD_NEGATIVE_WEIGHT, so the model learns what separates a real pattern from a noisy alert;
- tiers triage ALERTS, so thresholds come from out-of-fold predictions on the training months' alerts,
  each scored like a case: high at about 5% and medium at about 20% of clean alerts flagged.
"""

from __future__ import annotations

import hashlib
import itertools
import json
from dataclasses import dataclass, field
from datetime import UTC, datetime
from functools import lru_cache
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd
import xgboost as xgb
from sklearn.metrics import average_precision_score, roc_auc_score, roc_curve

from fincrime.config import get_settings
from fincrime.risk.features import FEATURE_DESCRIPTIONS, FEATURES, FeatureFrame

TEST_START = "2026-08"
CV_FOLDS = [["2026-04", "2026-05"], ["2026-06"], ["2026-07"]]  # validation months, expanding window
SEED = 42
GRID = {
    "max_depth": [3, 4, 6],
    "learning_rate": [0.05, 0.1],
    "n_estimators": [150, 300],
    "min_child_weight": [1, 3],
}
QUICK_PARAMS = {"max_depth": 4, "learning_rate": 0.1, "n_estimators": 150, "min_child_weight": 1}
FIXED = {
    "objective": "binary:logistic",
    "eval_metric": "aucpr",
    "subsample": 0.9,
    "colsample_bytree": 0.8,
    "tree_method": "hist",
    "random_state": SEED,
    "n_jobs": 4,
}
TARGET_FPR = {"high": 0.05, "medium": 0.20}  # among clean alerts (see module docstring)
HARD_NEGATIVE_WEIGHT = 10.0
OOS_BLOCKS = [  # blocked cross-validation for out-of-sample golden-case scores (4-month blocks)
    ["2025-12", "2026-01", "2026-02", "2026-03"],
    ["2026-04", "2026-05", "2026-06", "2026-07"],
    ["2026-08", "2026-09", "2026-10", "2026-11"],
]


def model_dir() -> Path:
    s = get_settings()
    return Path(s.risk_model_dir) if s.risk_model_dir else s.active_data_dir() / "models"


def recall_at_fpr(y: np.ndarray, p: np.ndarray, fpr_target: float) -> float:
    if y.sum() == 0 or (1 - y).sum() == 0:
        return float("nan")
    fpr, tpr, _ = roc_curve(y, p)
    return float(np.interp(fpr_target, fpr, tpr))


def threshold_at_fpr(y: np.ndarray, p: np.ndarray, fpr_target: float) -> float:
    """Smallest score threshold whose false-positive rate on the negatives is <= fpr_target."""
    neg = np.sort(p[y == 0])
    if len(neg) == 0:
        return 0.5
    k = int(np.floor(len(neg) * (1 - fpr_target)))
    return float(neg[min(k, len(neg) - 1)])


def metrics(y: np.ndarray, p: np.ndarray) -> dict[str, float]:
    both = y.sum() > 0 and (1 - y).sum() > 0
    return {
        "rows": int(len(y)),
        "positives": int(y.sum()),
        "auc_pr": float(average_precision_score(y, p)) if both else float("nan"),
        "roc_auc": float(roc_auc_score(y, p)) if both else float("nan"),
        "recall_at_1pct_fpr": recall_at_fpr(y, p, 0.01),
        "recall_at_5pct_fpr": recall_at_fpr(y, p, 0.05),
        "base_rate": float(y.mean()) if len(y) else float("nan"),
    }


def _weights(df: pd.DataFrame) -> np.ndarray:
    hard = (df["alerted"].to_numpy() == 1) & (df["label"].to_numpy() == 0) if "alerted" in df else False
    return np.where(hard, HARD_NEGATIVE_WEIGHT, 1.0)


def _fit(df: pd.DataFrame, params: dict[str, Any]) -> xgb.XGBClassifier:
    y = df["label"].to_numpy()
    pos = max(int(y.sum()), 1)
    m = xgb.XGBClassifier(**FIXED, **params, scale_pos_weight=(len(y) - pos) / pos)
    m.fit(df[FEATURES].astype(float), y, sample_weight=_weights(df), verbose=False)
    return m


def _alert_units(ff: FeatureFrame, tr: pd.DataFrame, oof: pd.Series) -> tuple[np.ndarray, np.ndarray]:
    ys, ps = [], []
    for _aid, (_month, keys) in ff.alert_rows.items():
        keys = [k for k in keys if k in oof.index]
        if not keys:
            continue
        p = oof.loc[keys].dropna()
        if p.empty:
            continue
        ys.append(int(tr.loc[[k for k in keys if k in tr.index], "label"].max()))
        ps.append(float(p.max()))
    return np.array(ys), np.array(ps)


def blocked_oof(df: pd.DataFrame, params: dict[str, Any]) -> pd.Series:
    """Out-of-sample prediction for every row: each 4-month block is scored by a model trained on the
    other blocks. Used only to evaluate golden cases honestly (most of them fall in training months)."""
    months = df.index.get_level_values("month")
    out = pd.Series(np.nan, index=df.index)
    for block in OOS_BLOCKS:
        va = months.isin(block)
        if not va.any() or df.loc[~va, "label"].sum() == 0:
            continue
        out[va] = _fit(df[~va], params).predict_proba(df.loc[va, FEATURES].astype(float))[:, 1]
    return out


def _cv(df: pd.DataFrame, params: dict[str, Any]) -> tuple[float, pd.Series]:
    """Mean AUC-PR over the expanding-window folds, plus out-of-fold predictions."""
    months = df.index.get_level_values("month")
    scores, oof = [], pd.Series(np.nan, index=df.index)
    for val in CV_FOLDS:
        tr = months < min(val)
        va = months.isin(val)
        if df.loc[tr, "label"].sum() == 0 or df.loc[va, "label"].sum() == 0:
            continue
        m = _fit(df[tr], params)
        p = m.predict_proba(df.loc[va, FEATURES].astype(float))[:, 1]
        oof[va] = p
        scores.append(average_precision_score(df.loc[va, "label"], p))
    return (float(np.mean(scores)) if scores else float("nan")), oof


@dataclass
class TrainResult:
    version: str
    path: Path
    params: dict[str, Any]
    cv_auc_pr: float
    thresholds: dict[str, float]
    train: dict[str, float]
    test: dict[str, float]
    test_by_pattern: dict[str, dict[str, int]]
    fairness: dict[str, list[dict[str, Any]]]
    shap_global: list[dict[str, Any]]
    grid_results: list[dict[str, Any]] = field(default_factory=list)


def train(ff: FeatureFrame, data_size: str, tune: bool = True, out_dir: Path | None = None) -> TrainResult:
    df = ff.df
    months = df.index.get_level_values("month")
    tr, te = df[months < TEST_START], df[months >= TEST_START]

    grid_results = []
    if tune:
        for values in itertools.product(*GRID.values()):
            params = dict(zip(GRID, values, strict=True))
            score, _ = _cv(tr, params)
            grid_results.append({**params, "cv_auc_pr": round(score, 4)})
        best = max(grid_results, key=lambda r: (np.nan_to_num(r["cv_auc_pr"]), -r["n_estimators"]))
        params = {k: best[k] for k in GRID}
        cv_score = best["cv_auc_pr"]
    else:
        params = dict(QUICK_PARAMS)
    cv_score, oof = _cv(tr, params)

    model = _fit(tr, params)
    p_tr = model.predict_proba(tr[FEATURES].astype(float))[:, 1]
    p_te = model.predict_proba(te[FEATURES].astype(float))[:, 1] if len(te) else np.array([])

    # Thresholds: tiers triage alerts, so calibrate on alert units scored exactly like a case (highest
    # out-of-fold score over the customer's accounts in the alert month and the month before). Fall
    # back to all out-of-fold rows, then in-sample predictions, when there are too few units.
    y_cal, p_cal = _alert_units(ff, tr, oof)
    if (y_cal == 0).sum() < 10:
        have = oof.notna().to_numpy()
        y_cal = tr["label"].to_numpy()[have] if have.any() else tr["label"].to_numpy()
        p_cal = oof.to_numpy()[have] if have.any() else p_tr
    thresholds = {tier: threshold_at_fpr(y_cal, p_cal, f) for tier, f in TARGET_FPR.items()}
    thresholds["medium"] = min(thresholds["medium"], thresholds["high"])

    y_te = te["label"].to_numpy()
    test = metrics(y_te, p_te)
    tier_te = np.where(p_te >= thresholds["high"], 2, np.where(p_te >= thresholds["medium"], 1, 0))
    test["recall_medium_or_high"] = float((tier_te[y_te == 1] >= 1).mean()) if y_te.sum() else float("nan")
    test["fpr_medium_or_high"] = float((tier_te[y_te == 0] >= 1).mean()) if (1 - y_te).sum() else float("nan")
    al = te["alerted"].to_numpy() == 1
    test["alerted"] = {
        **metrics(y_te[al], p_te[al]),
        "recall_medium_or_high": float((tier_te[al & (y_te == 1)] >= 1).mean())
        if (al & (y_te == 1)).any()
        else None,
        "fpr_medium_or_high": float((tier_te[al & (y_te == 0)] >= 1).mean())
        if (al & (y_te == 0)).any()
        else None,
    }
    by_pattern: dict[str, dict[str, int]] = {}
    for pat, t in zip(te["pattern"], tier_te, strict=True):
        if pat == "none":
            continue
        d = by_pattern.setdefault(pat, {"rows": 0, "flagged": 0})
        d["rows"] += 1
        d["flagged"] += int(t >= 1)

    fairness = _fairness(te, tier_te)
    contribs = model.get_booster().predict(xgb.DMatrix(te[FEATURES].astype(float)), pred_contribs=True)
    shap_global = sorted(
        (
            {
                "feature": f,
                "mean_abs_shap": float(np.abs(contribs[:, i]).mean()),
                "description": FEATURE_DESCRIPTIONS[f],
            }
            for i, f in enumerate(FEATURES)
        ),
        key=lambda r: -r["mean_abs_shap"],
    )

    data_hash = hashlib.sha256(
        pd.util.hash_pandas_object(df[[*FEATURES, "label"]], index=True).to_numpy().tobytes()
        + json.dumps([params, FIXED, TARGET_FPR, HARD_NEGATIVE_WEIGHT], sort_keys=True).encode()
    ).hexdigest()[:8]
    trained_at = datetime.now(UTC).replace(microsecond=0)
    version = f"xgb-{data_size}-{trained_at:%Y%m%d}-{data_hash}"
    path = (out_dir or model_dir()) / version
    path.mkdir(parents=True, exist_ok=True)
    model.save_model(path / "model.json")
    meta = {
        "version": version,
        "trained_at": trained_at.isoformat(),
        "data_size": data_size,
        "data_hash": data_hash,
        "xgboost_version": xgb.__version__,
        "features": FEATURES,
        "params": {**FIXED, **params},
        "cv_auc_pr": cv_score,
        "split": {
            "train_months": sorted(set(tr.index.get_level_values("month"))),
            "test_months": sorted(set(te.index.get_level_values("month"))),
        },
        "thresholds": thresholds,
        "target_fpr_alerted": TARGET_FPR,
        "hard_negative_weight": HARD_NEGATIVE_WEIGHT,
        "train": metrics(tr["label"].to_numpy(), p_tr),
        "test": test,
        "test_by_pattern": by_pattern,
        "fairness": fairness,
        "shap_global": shap_global,
        "grid_results": grid_results,
    }
    (path / "meta.json").write_text(json.dumps(meta, indent=2, default=float))
    _shap_chart(shap_global, path / "shap_global.png")
    (path.parent / "current.txt").write_text(version)
    load.cache_clear()
    return TrainResult(
        version=version,
        path=path,
        params=params,
        cv_auc_pr=cv_score,
        thresholds=thresholds,
        train=meta["train"],
        test=test,
        test_by_pattern=by_pattern,
        fairness=fairness,
        shap_global=shap_global,
        grid_results=grid_results,
    )


def _fairness(te: pd.DataFrame, tier: np.ndarray) -> dict[str, list[dict[str, Any]]]:
    """Flag rate (medium or high) and false-positive rate per group on the test months.

    Nationality and residence are not model inputs; this checks that the model does not pick them up
    through proxies (docs/08_governance.md 8.3: avoid discriminatory de-risking).
    """
    out: dict[str, list[dict[str, Any]]] = {}
    flagged = tier >= 1
    y = te["label"].to_numpy()
    for col in ("nationality", "residence_country", "segment"):
        vals = te[col].to_numpy()
        top = pd.Series(vals).value_counts().index[:6]
        groups = [g if g in set(top) else "other" for g in vals]
        rows = []
        for g in [*top, "other"]:
            m = np.array([x == g for x in groups])
            if not m.any():
                continue
            neg = m & (y == 0)
            rows.append(
                {
                    "group": str(g),
                    "rows": int(m.sum()),
                    "positives": int(y[m].sum()),
                    "flag_rate": float(flagged[m].mean()),
                    "fpr": float(flagged[neg].mean()) if neg.any() else float("nan"),
                }
            )
        out[col] = rows
    return out


def _shap_chart(shap_global: list[dict[str, Any]], path: Path, top: int = 15) -> None:
    import matplotlib

    matplotlib.use("Agg")
    import matplotlib.pyplot as plt

    rows = shap_global[:top][::-1]
    fig, ax = plt.subplots(figsize=(7, 0.32 * len(rows) + 1))
    ax.barh([r["feature"] for r in rows], [r["mean_abs_shap"] for r in rows], color="#3b6ea5")
    ax.set_xlabel("mean |SHAP value| (log-odds), test months")
    ax.set_title("Risk model: global feature importance")
    ax.spines[["top", "right"]].set_visible(False)
    fig.tight_layout()
    fig.savefig(path, dpi=120)
    plt.close(fig)


@dataclass
class LoadedModel:
    version: str
    booster: xgb.Booster
    meta: dict[str, Any]
    path: Path

    @property
    def thresholds(self) -> dict[str, float]:
        return self.meta["thresholds"]

    def predict(self, X: pd.DataFrame) -> np.ndarray:  # noqa: N803
        return self.booster.predict(xgb.DMatrix(X[self.meta["features"]].astype(float)))

    def contributions(self, X: pd.DataFrame) -> np.ndarray:  # noqa: N803
        """Exact TreeSHAP values in log-odds; last column is the bias (expected value)."""
        return self.booster.predict(xgb.DMatrix(X[self.meta["features"]].astype(float)), pred_contribs=True)

    def tier(self, p: float) -> str:
        t = self.thresholds
        return "high" if p >= t["high"] else "medium" if p >= t["medium"] else "low"


@lru_cache
def load(root: str | None = None, version: str | None = None) -> LoadedModel | None:
    base = Path(root) if root else model_dir()
    current = base / "current.txt"
    version = version or (current.read_text().strip() if current.exists() else None)
    if not version or not (base / version / "model.json").exists():
        return None
    booster = xgb.Booster()
    booster.load_model(base / version / "model.json")
    meta = json.loads((base / version / "meta.json").read_text())
    if meta["features"] != FEATURES:
        raise RuntimeError(
            f"risk model {version} was trained with a different feature list; retrain with "
            "`uv run fincrime train-risk`"
        )
    return LoadedModel(version, booster, meta, base / version)
