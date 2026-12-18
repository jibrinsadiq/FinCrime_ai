"""Fixes from the second Day 7 live eval (D20): primary typology, multi-account transactions,
counterparties linked to cited transactions, and scoring of the new shapes."""

from __future__ import annotations

import json
from types import SimpleNamespace

import pytest
from pydantic import ValidationError
from sqlalchemy import select

from fincrime.agents.runner import with_linked_evidence
from fincrime.agents.schemas import ComplianceSubmission
from fincrime.case.state import EvidenceItem
from fincrime.db.models import Account, Transaction
from fincrime.evaluation.harness import _param_match
from fincrime.services.preprocess import preprocess
from fincrime.tools.registry import ToolContext, TxnArgs, call_tool
from tests.helpers import principal

NARRATIVE = {k: "x" for k in ("who", "what", "when", "where", "why", "how")}


def _comp(**kw):
    body = {
        "summary": "s",
        "typologies": ["profile_mismatch", "mule_network"],
        "risk_signals": [],
        "evidence": [{"ref": "TXN-0000001", "kind": "transaction"}],
        "confidence": 0.7,
        "recommendation": "draft_sar",
        "narrative": NARRATIVE,
    }
    body.update(kw)
    return ComplianceSubmission.model_validate(body)


def test_primary_typology_is_listed_first():
    sub = _comp(primary_typology="mule_network")
    assert sub.typologies == ["mule_network", "profile_mismatch"]


def test_primary_typology_defaults_to_first_tag():
    assert _comp().primary_typology == "profile_mismatch"


def test_closing_clears_typologies():
    sub = _comp(recommendation="close_false_positive", primary_typology="pass_through")
    assert sub.primary_typology is None and sub.typologies == []


def test_txn_args_need_an_account():
    with pytest.raises(ValidationError):
        TxnArgs()
    with pytest.raises(ValidationError):
        TxnArgs(account_ids=["bad"])
    assert TxnArgs(account_id="ACC-000001", account_ids=["ACC-000001", "ACC-000002"]).accounts() == [
        "ACC-000001",
        "ACC-000002",
    ]


def _multi_account_case(db, golden, users):
    p = principal(users["USR-004"])
    for g in golden:
        case = preprocess(db, p, g["case_id"])
        accts = ToolContext(db=db, principal=p, case=case, agent="investigator").scope_accounts()
        if len(accts) >= 2:
            return p, case, sorted(accts)
    pytest.skip("no multi-account case in the small dataset")


def test_get_transactions_fetches_several_accounts_in_one_call(db, golden, users):
    p, case, accts = _multi_account_case(db, golden, users)
    ctx = ToolContext(db=db, principal=p, case=case, agent="investigator")
    rows = json.loads(call_tool(ctx, "get_transactions", {"account_ids": accts[:3], "limit": 5}))
    assert {r["account_id"] for r in rows} <= set(accts[:3]) and len({r["account_id"] for r in rows}) >= 2
    assert all(len([r for r in rows if r["account_id"] == a]) <= 5 for a in accts[:3])
    # Scope still applies to every account in the list
    other = db.scalars(select(Account.account_id).where(Account.account_id.not_in(accts))).first()
    out = json.loads(call_tool(ctx, "get_transactions", {"account_ids": [accts[0], other]}))
    assert "outside this case" in out["error"]
    # And the eval counts the call for each account it covered
    call = SimpleNamespace(params={"account_ids": accts[:3]}, param_digests={})
    assert _param_match(call, "account_id", accts[1])


def test_counterparties_of_cited_transactions_are_linked(db):
    txns = db.scalars(select(Transaction).limit(3)).all()
    ev = [EvidenceItem(ref=t.txn_id, kind="transaction", source_agent="investigator") for t in txns]
    ev.append(EvidenceItem(ref=txns[0].counterparty_id, kind="counterparty", note="mine"))
    out = with_linked_evidence(db, ev)
    assert out[: len(ev)] == ev  # the agent's items are kept, first
    refs = [e.ref for e in out]
    assert len(refs) == len(set(refs))
    assert {t.counterparty_id for t in txns} <= set(refs)
    assert all("linked automatically" in e.note for e in out[len(ev) :])


def test_other_leg_of_an_internal_transfer_is_linked(db):
    from fincrime.db.models import Counterparty

    t = db.scalars(
        select(Transaction)
        .join(Counterparty, Counterparty.counterparty_id == Transaction.counterparty_id)
        .where(Counterparty.is_internal.is_(True), Transaction.direction == "out")
    ).first()
    if t is None:
        pytest.skip("no internal transfer in the small dataset")
    other_acct = db.get(Counterparty, t.counterparty_id).linked_account_id
    ev = [EvidenceItem(ref=t.txn_id, kind="transaction")]
    out = with_linked_evidence(db, ev, {t.account_id, other_acct})
    legs = [e for e in out if e.kind == "transaction" and e.ref != t.txn_id]
    assert len(legs) == 1 and "Other leg" in legs[0].note
    leg = db.get(Transaction, legs[0].ref)
    assert leg.account_id == other_acct and leg.direction == "in" and leg.amount_usd == t.amount_usd
    # Not linked when the other account is outside the case
    assert not [e for e in with_linked_evidence(db, ev, {t.account_id}) if e.kind == "transaction"][1:]


def test_long_summary_and_evidence_are_trimmed_not_rejected():
    from fincrime.agents.schemas import MAX_EVIDENCE_ITEMS, MAX_SUMMARY_CHARS

    long = "The mule accounts forwarded funds to the collector. " * 100
    ev = [{"ref": f"TXN-{i:07d}", "kind": "transaction"} for i in range(1, 60)]
    sub = _comp(summary=long, evidence=ev)
    assert len(sub.summary) <= MAX_SUMMARY_CHARS and sub.summary.endswith("by the system]")
    assert ". [summary" in sub.summary  # cut at a sentence end
    assert len(sub.evidence) == MAX_EVIDENCE_ITEMS and sub.evidence[0].ref == "TXN-0000001"
    assert _comp(summary="short").summary == "short"


def test_invalid_id_error_lists_valid_forms(db, users):
    from fincrime.agents.schemas import SpecialistSubmission, validate

    sub = SpecialistSubmission(summary="s", evidence=[{"ref": "KYC-002075", "kind": "kyc"}], confidence=0.5)
    errs = validate(db, principal(users["USR-004"]), sub, "KYC-002075")
    assert errs and "not a valid id" in errs[0] and "CUS-000123" in errs[0]
