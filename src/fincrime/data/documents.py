"""Template-based synthetic documents: internal policy, typology notes, a regulation summary,
past cases and adverse media. No LLM is used, so output is reproducible and free.

The FATF summary is a short paraphrase; Day 5 adds the full paraphrased corpus in `corpus.py`.
"""

from __future__ import annotations

import random

TYPOLOGY_NOTES = {
    "structuring": (
        "Structuring (smurfing)",
        "Cash is split into deposits just below the reporting threshold, often across several "
        "branches or days, to avoid threshold reports. Indicators: repeated cash deposits at "
        "90-99% of the threshold, deposits at different branches, cash quickly moved out by wire.",
    ),
    "pass_through": (
        "Rapid pass-through (transit account)",
        "Funds arrive and leave almost immediately, leaving a near-zero balance. The account is a "
        "transit point in a layering chain. Indicators: large inbound wire, most of it sent on within "
        "48 hours, foreign counterparties, no link to the customer's stated activity.",
    ),
    "round_tripping": (
        "Round-tripping",
        "Money leaves the customer and returns, disguised as a different kind of income (loan, "
        "investment, repayment), often via a company the customer controls. Indicators: outbound and "
        "inbound amounts of similar size within days, intermediaries abroad, related-party links.",
    ),
    "mule_network": (
        "Money mule networks",
        "Many accounts, often newly opened by young people, receive funds from unrelated senders and "
        "forward them to a collector. Indicators: new accounts, student profiles, shared devices or "
        "addresses, many small inbound payments, fast onward transfers, crypto exchange cash-out.",
    ),
    "layering_shell": (
        "Layering through shell companies",
        "Recently formed companies with shared directors or addresses pass funds between each other "
        "with invoices for vague services, then send them offshore. Indicators: circular payments, "
        "new incorporations, common director, offshore beneficiary, round invoice amounts.",
    ),
    "sanctions_exposure": (
        "Sanctions exposure",
        "Payments to or from a party on a sanctions list, or a close name variant of one. Any true "
        "match must be frozen and reported under the sanctions procedure, not only as suspicious activity.",
    ),
    "pep_unusual_activity": (
        "Politically exposed persons (PEPs)",
        "PEPs carry higher corruption risk and need enhanced due diligence. Indicators: income far "
        "above the declared source of wealth, payments from foreign companies described as consultancy, "
        "links to state contracts.",
    ),
    "profile_mismatch": (
        "Activity inconsistent with customer profile",
        "The account is used in a way the customer's KYC profile does not explain, such as business "
        "turnover through a personal or student account. May indicate account renting or an "
        "unregistered business.",
    ),
    "high_risk_geography": (
        "High-risk jurisdictions",
        "Payments to jurisdictions under FATF call-for-action or with weak AML controls, especially "
        "with vague references, need enhanced scrutiny and a clear business rationale.",
    ),
}


def policies(threshold: float, high_risk: list[str]) -> list[tuple[str, str]]:
    return [
        (
            "AML Policy: Transaction Monitoring and Escalation (synthetic)",
            f"""## 1. Purpose
Sets how alerts are reviewed and escalated at the bank (fictional policy for the FinCrime AI demo).

## 2. Thresholds
- Cash reporting threshold: {threshold:,.0f} USD equivalent. Repeated deposits between 90% and 99%
  of this threshold within 14 days must be reviewed for structuring.
- Pass-through: inbound funds of 20,000 USD or more with 90% or more sent on within 48 hours.
- Profile deviation: monthly turnover above 4 times the expected monthly volume.
- High-risk jurisdictions: {", ".join(high_risk)} (review against the current FATF list).

## 3. Escalation
- L1 analysts review alerts and either close them with a reason or escalate to L2.
- L2 analysts complete the investigation and recommend closure or a suspicious activity report (SAR).
- The MLRO approves every SAR (four-eyes principle). Analysts must not inform the customer
  (tipping-off is prohibited).

## 4. Timelines
- Alerts reviewed within 5 working days; escalated cases decided within 20 working days.
""",
        ),
        (
            "Sanctions Screening Procedure (synthetic)",
            """## Screening
All customers and payment counterparties are screened against sanctions lists. Fuzzy matches with a
similarity of 0.88 or more are reviewed by an analyst.

## True match
Freeze the funds, do not process the payment, and escalate to the MLRO the same day.

## False positive
Record the reason (different date of birth, nationality or identifier) and close.""",
        ),
        (
            "Enhanced Due Diligence for PEPs (synthetic)",
            """## Scope
Politically exposed persons, their family members and close associates.

## Requirements
- Senior management approval to open or keep the relationship.
- Source of wealth and source of funds verified with documents.
- Ongoing enhanced monitoring; any activity well above the declared profile is escalated to L2.
- Access to PEP cases is limited to staff with PEP clearance.""",
        ),
    ]


def typologies() -> list[tuple[str, str]]:
    from fincrime.data.corpus import INVESTIGATION_STEPS

    return [
        (
            f"Typology note: {title}",
            f"## Description and indicators\n{body}\n\n## Investigation steps\n{INVESTIGATION_STEPS[key]}",
        )
        for key, (title, body) in TYPOLOGY_NOTES.items()
    ]


def fatf_summary() -> tuple[str, str]:
    return (
        "FATF Recommendations: short summary of selected items (paraphrased)",
        """This is a short paraphrase for development. Use the official FATF text for anything formal.

- Recommendation 1: take a risk-based approach to money laundering and terrorist financing risks.
- Recommendation 6: apply targeted financial sanctions without delay.
- Recommendation 10: carry out customer due diligence, including identifying beneficial owners.
- Recommendation 12: apply enhanced measures to politically exposed persons.
- Recommendation 20: report suspicious transactions promptly to the financial intelligence unit.
- Recommendation 21: protect reporting staff and prohibit tipping-off.""",
    )


def past_case(pattern: str, r: random.Random) -> tuple[str, str]:
    title, _ = TYPOLOGY_NOTES[pattern]
    outcome = r.choice(["SAR filed", "SAR filed and relationship exited", "Closed after enhanced review"])
    ref = f"PC-{r.randint(1000, 9999)}"
    return (
        f"Past case {ref}: {title}",
        f"""Case reference {ref} (fictional). Pattern investigated: {title.lower()}.

## Summary
The alert was reviewed by L2 and the MLRO. Evidence included transaction history, KYC records and
counterparty research.

## Outcome
{outcome}.

## Lessons
Check related parties and the full flow of funds, not only the alerted transaction.""",
    )


def adverse_media(name: str, text: str, r: random.Random) -> tuple[str, str]:
    outlet = r.choice(["The Northern Ledger", "City Business Review", "Southcoast Gazette", "Midlands Post"])
    return (
        f"{outlet}: article mentioning {name}",
        f"""Source: {outlet} (fictional outlet). Published {r.randint(1, 28)}/{r.randint(1, 12)}/2026.

{text}""",
    )
