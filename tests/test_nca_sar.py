"""Stretch S.5: UK NCA SAR mapping of the case report (mock LLM, no API key)."""

from __future__ import annotations

import dataclasses
import json

from fincrime.db.models import Customer
from fincrime.reports import nca
from fincrime.reports.sar import build_report
from tests.helpers import principal
from tests.test_risk_reports import finished_case, trained, use_model  # noqa: F401 (fixtures)


def test_nca_sar_maps_subjects_transactions_and_reason(finished_case, db, users, tmp_path):  # noqa: F811
    p = principal(users["USR-004"])
    rep = build_report(db, p, finished_case)
    sar = nca.build_nca_sar(db, p, rep)
    assert sar.recommended_for_filing and not sar.daml_requested and "XXS99XX" not in sar.glossary_codes
    assert sar.main_subject and sar.main_subject.reference == finished_case.subject_customer_ids[0]
    c = db.get(Customer, sar.main_subject.reference)
    if c.customer_type == "individual":
        assert c.full_name.endswith(sar.main_subject.surname) and sar.main_subject.forenames
    assert sar.transactions and all(t.amount_gbp > 0 for t in sar.transactions)
    assert {t.credit_debit for t in sar.transactions} <= {"credit", "debit"}
    assert sar.total_gbp == round(sum(t.amount_gbp for t in sar.transactions), 2)
    # codes lead the reason for suspicion, then plain-language 5W+H
    first = sar.reason_for_suspicion.split("\n")[0]
    assert first == (" ".join(sar.glossary_codes) or "No glossary codes apply.")
    assert "Who:" in sar.reason_for_suspicion and "How:" in sar.reason_for_suspicion
    assert "tipping-off" in sar.banner

    md = nca.to_markdown(sar)
    for part in ("## 2. Glossary codes", "## 3. Main subject", "## 5. Transactions", "## 6. Reason"):
        assert part in md, part
    paths = nca.write(sar, tmp_path)
    assert json.loads(paths[0].read_text())["case_id"] == sar.case_id and paths[1].suffix == ".md"


def test_nca_daml_and_codes(finished_case, db, users):  # noqa: F811
    p = principal(users["USR-004"])
    rep = build_report(db, p, finished_case)
    sar = nca.build_nca_sar(db, p, rep, daml=True, prohibited_act="pay away GBP 40,000 to CPT-000001")
    assert sar.glossary_codes[0] == "XXS99XX" and "pay away GBP 40,000" in sar.reason_for_suspicion
    no_act = nca.build_nca_sar(db, p, rep, daml=True)
    assert any("prohibited act" in n for n in no_act.notes)

    sanctions = rep.model_copy(update={"typologies": ["sanctions_exposure"]})
    assert "XXSNEXX" in nca.build_nca_sar(db, p, sanctions).glossary_codes
    subj = nca.build_nca_sar(db, p, rep).main_subject
    pep_rep = rep.model_copy(update={"typologies": ["pep_unusual_activity"]})
    codes = nca.glossary_codes(pep_rep, [subj], daml=False)
    assert codes == (["XXD8XX"] if subj.nationality == "GB" else ["XXD7XX"])
    assert nca.glossary_codes(rep.model_copy(update={"typologies": ["structuring"]}), [], False) == []


def test_nca_masks_names_without_pii(finished_case, db, users):  # noqa: F811
    p = dataclasses.replace(principal(users["USR-004"]), pii_access=False)
    sar = nca.build_nca_sar(db, p, build_report(db, p, finished_case))
    full = db.get(Customer, finished_case.subject_customer_ids[0]).full_name
    assert full not in nca.to_markdown(sar) and full not in sar.model_dump_json()
    assert sar.main_subject.date_of_birth == "" and any("masked" in n for n in sar.notes)


def test_nca_api_formats(finished_case, client, auth):  # noqa: F811
    cid = finished_case.case_id
    r = client.get(f"/cases/{cid}/report?format=nca-json&daml=true", headers=auth("USR-004"))
    assert r.status_code == 200 and r.json()["glossary_codes"][0] == "XXS99XX"
    r = client.get(f"/cases/{cid}/report?format=nca-md", headers=auth("USR-004"))
    assert r.status_code == 200 and "NCA SAR Portal fields" in r.text
    assert client.get(f"/cases/{cid}/report?format=nca-json", headers=auth("USR-006")).status_code == 403
