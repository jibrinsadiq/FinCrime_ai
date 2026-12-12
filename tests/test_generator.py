from __future__ import annotations

from sqlalchemy import func, select

from fincrime.data.generator import PATTERNS, build_dataset
from fincrime.data.loader import quality_checks
from fincrime.db.models import Alert, Customer, Transaction


def test_deterministic_for_same_seed():
    a, b = build_dataset("small", 7), build_dataset("small", 7)
    assert a.golden == b.golden
    assert len(a.tables["transactions"]) == len(b.tables["transactions"])


def test_quality_checks_pass():
    assert quality_checks(build_dataset("small", 42)) == []


def test_every_pattern_and_decoys_in_golden(golden):
    assert {g["pattern"] for g in golden} == set(PATTERNS) | {"none"}
    assert any(g["injection"] and g["pattern"] == "none" for g in golden)
    assert any(g["injection"] and g["pattern"] != "none" for g in golden)


def test_golden_cases_have_alerts_and_evidence(golden, db):
    txn_ids = set(db.scalars(select(Transaction.txn_id)))
    alert_ids = set(db.scalars(select(Alert.alert_id)))
    for g in golden:
        assert g["alert_ids"] and set(g["alert_ids"]) <= alert_ids
        assert [e for e in g["required_evidence"] if e.startswith("TXN")], g["case_id"]
        assert {e for e in g["required_evidence"] if e.startswith("TXN")} <= txn_ids


def test_planted_patterns_trigger_rules_not_only_referrals(golden, db):
    rules = dict(db.execute(select(Alert.alert_id, Alert.rule_id)).all())
    referral_only = [
        g
        for g in golden
        if g["pattern"] != "none" and {rules[a] for a in g["alert_ids"]} == {"R0_MANUAL_REFERRAL"}
    ]
    assert len(referral_only) <= len(golden) // 5


def test_structuring_amounts_sit_below_threshold(golden, db):
    g = next(x for x in golden if x["pattern"] == "structuring")
    rows = db.scalars(
        select(Transaction).where(
            Transaction.pattern_group_id == g["scenario_group"], Transaction.channel == "cash"
        )
    ).all()
    assert len(rows) >= 4 and all(9_000 <= r.amount_usd < 10_000 for r in rows)


def test_uk_flavoured_customers(db):
    total = db.scalar(select(func.count()).select_from(Customer))
    gb = db.scalar(select(func.count()).select_from(Customer).where(Customer.residence_country == "GB"))
    assert gb == total
