"""End-to-end training job: features -> train/tune -> golden-case evaluation -> model card.

`uv run fincrime train-risk` calls `run()`.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from sqlalchemy.orm import Session

from fincrime.config import PROJECT_ROOT, get_settings
from fincrime.risk import model as risk_model
from fincrime.risk.card import write_model_card
from fincrime.risk.evaluate import evaluate_cases, load_golden
from fincrime.risk.features import build_features


def run(
    db: Session,
    data_size: str,
    tune: bool = True,
    out_dir: Path | None = None,
    data_dir: Path | None = None,
    card_copy: Path | None = None,
) -> dict[str, Any]:
    ff = build_features(db)
    res = risk_model.train(ff, data_size, tune=tune, out_dir=out_dir)
    m = risk_model.load(str(res.path.parent), res.version)
    assert m is not None
    golden = load_golden(data_dir or get_settings().active_data_dir())
    meta = json.loads((res.path / "meta.json").read_text())
    if golden:
        meta["golden_cases"] = evaluate_cases(db, ff, m, golden)
        oos = risk_model.blocked_oof(ff.df, res.params)
        meta["golden_cases_oos"] = evaluate_cases(db, ff, m, golden, probs=oos)
    (res.path / "meta.json").write_text(json.dumps(meta, indent=2, default=float))
    card = write_model_card(meta, res.path / "model_card.md", image="shap_global.png")
    if card_copy is not None:  # committed copy (docs/13_model_card.md) for the full dataset
        card_copy.parent.mkdir(parents=True, exist_ok=True)
        write_model_card(meta, card_copy, image=None)
        (card_copy.parent / "img").mkdir(exist_ok=True)
        (card_copy.parent / "img" / "shap_global.png").write_bytes(
            (res.path / "shap_global.png").read_bytes()
        )
    risk_model.load.cache_clear()
    return {"version": res.version, "path": str(res.path), "model_card": str(card), **meta}


DOCS_CARD = PROJECT_ROOT / "docs" / "13_model_card.md"
