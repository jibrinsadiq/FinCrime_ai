"""Write a generated Dataset to SQLite, the docs folder and the golden file, then run quality checks."""

from __future__ import annotations

import json
from datetime import date, datetime
from pathlib import Path
from typing import Any

from sqlalchemy import insert

from fincrime.config import PROJECT_ROOT, get_settings
from fincrime.data.generator import PATTERNS, Dataset, build_dataset
from fincrime.db import models as m
from fincrime.db.session import init_db, make_engine

TABLE_ORDER = [
    ("users", m.User),
    ("customers", m.Customer),
    ("accounts", m.Account),
    ("counterparties", m.Counterparty),
    ("transactions", m.Transaction),
    ("kyc_profiles", m.KYCProfile),
    ("customer_relationships", m.CustomerRelationship),
    ("watchlist_entries", m.WatchlistEntry),
    ("alerts", m.Alert),
    ("cases", m.Case),
    ("documents", m.Document),
]


def _json_default(o: Any) -> str:
    if isinstance(o, (date, datetime)):
        return o.isoformat()
    raise TypeError(type(o))


def quality_checks(ds: Dataset) -> list[str]:
    """Return a list of problems; empty means the dataset is consistent."""
    t = ds.tables
    problems = []
    txn_ids = {x["txn_id"] for x in t["transactions"]}
    cpt_ids = {x["counterparty_id"] for x in t["counterparties"]}
    acct_ids = {x["account_id"] for x in t["accounts"]}
    alert_ids = {x["alert_id"] for x in t["alerts"]}
    if len(txn_ids) != len(t["transactions"]):
        problems.append("duplicate transaction ids")
    for x in t["transactions"]:
        if x["account_id"] not in acct_ids or x["counterparty_id"] not in cpt_ids:
            problems.append(f"{x['txn_id']} has a dangling reference")
            break
    found = {g["pattern"] for g in ds.golden}
    for p in PATTERNS:
        if p not in found:
            problems.append(f"pattern {p} missing from golden set")
    if "none" not in found:
        problems.append("no clean false-positive cases")
    if not any(g["injection"] for g in ds.golden):
        problems.append("no prompt-injection decoys")
    for g in ds.golden:
        if not g["alert_ids"] or not set(g["alert_ids"]) <= alert_ids:
            problems.append(f"{g['case_id']} has no valid alert")
        for ev in g["required_evidence"]:
            if ev not in txn_ids and ev not in cpt_ids:
                problems.append(f"{g['case_id']} evidence {ev} not found")
    labelled = sum(1 for x in t["transactions"] if x["pattern_label"] != "none")
    if not 0 < labelled < 0.1 * len(t["transactions"]):
        problems.append(f"unexpected share of labelled transactions: {labelled}")
    return problems


def generate_and_load(
    size: str = "small", seed: int | None = None, out_dir: Path | None = None, copy_golden: bool = True
) -> dict[str, Any]:
    settings = get_settings()
    seed = settings.data_seed if seed is None else seed
    ds = build_dataset(size, seed, settings.cash_threshold_usd, settings.high_risk_countries)
    problems = quality_checks(ds)
    if problems:
        raise RuntimeError("Data quality checks failed:\n- " + "\n- ".join(problems))

    out_dir = out_dir or settings.data_dir(size)
    out_dir.mkdir(parents=True, exist_ok=True)
    db_path = out_dir / "fincrime.db"
    if db_path.exists():
        db_path.unlink()
    engine = make_engine(f"sqlite:///{db_path.as_posix()}")
    init_db(engine)
    with engine.begin() as conn:
        for name, model in TABLE_ORDER:
            rows = ds.tables.get(name, [])
            for i in range(0, len(rows), 5000):
                conn.execute(insert(model), rows[i : i + 5000])
    engine.dispose()

    for rel, text in ds.documents.items():
        p = out_dir / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(text, encoding="utf-8")

    golden_lines = "\n".join(json.dumps(g, default=_json_default) for g in ds.golden) + "\n"
    (out_dir / "golden_cases.jsonl").write_text(golden_lines, encoding="utf-8")
    if copy_golden:  # committed copy for review in the repo
        golden_dir = PROJECT_ROOT / "data" / "golden"
        golden_dir.mkdir(parents=True, exist_ok=True)
        (golden_dir / f"cases_{size}.jsonl").write_text(golden_lines, encoding="utf-8")

    summary = {name: len(ds.tables.get(name, [])) for name, _ in TABLE_ORDER}
    summary["golden_cases"] = len(ds.golden)
    summary["labelled_transactions"] = sum(
        1 for x in ds.tables["transactions"] if x["pattern_label"] != "none"
    )
    summary["alerts_by_rule"] = {}
    for a in ds.tables["alerts"]:
        summary["alerts_by_rule"][a["rule_id"]] = summary["alerts_by_rule"].get(a["rule_id"], 0) + 1
    summary["database"] = str(db_path)
    (out_dir / "summary.json").write_text(json.dumps(summary, indent=2), encoding="utf-8")
    return summary


def ensure_extra_users(db: Any) -> int:
    """Add users introduced after a database was generated (e.g. the Day 7 deputy MLRO)."""
    from fincrime.data.generator import EXTRA_USERS

    added = 0
    for u in EXTRA_USERS:
        if db.get(m.User, u["user_id"]) is None:
            db.add(m.User(**u))
            added += 1
    if added:
        db.commit()
    return added
