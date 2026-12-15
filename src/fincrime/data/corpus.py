"""Knowledge-base corpus for hybrid RAG (Day 5, decision D17 item 5).

Everything here is written for this project in our own words:
- the 40 FATF Recommendations, paraphrased one section per Recommendation and grouped as FATF groups
  them (A to G). They are NOT the official text; use the FATF website for anything formal;
- suspicious activity report (SAR) guidance in generic 5W+H form;
- investigation steps for each typology (added to the Day 2 typology notes);
- one superseded policy version, so retrieval can prove it excludes out-of-date documents.

No random numbers are used, so adding this corpus does not change the rest of the synthetic data.
"""

from __future__ import annotations

PARAPHRASE_NOTE = (
    "Paraphrase written for the FinCrime AI demo. It is not the official FATF text; "
    "read the FATF Recommendations themselves for anything formal."
)

# group letter, group title, [(number, title, paraphrase)]
FATF_GROUPS: list[tuple[str, str, list[tuple[int, str, str]]]] = [
    (
        "A",
        "AML/CFT policies and coordination",
        [
            (
                1,
                "Assessing risks and applying a risk-based approach",
                "Countries should identify and understand the money laundering and terrorist financing "
                "risks they face and put resources where the risk is highest. Banks and other obliged "
                "firms must do the same for their own business: assess their risks, apply stronger "
                "controls where risk is higher and may apply simplified measures where it is proven low.",
            ),
            (
                2,
                "National cooperation and coordination",
                "Policy makers, the financial intelligence unit, supervisors and law enforcement should "
                "coordinate national AML/CFT policy, share information domestically and review the "
                "policies regularly against the national risk assessment.",
            ),
        ],
    ),
    (
        "B",
        "Money laundering and confiscation",
        [
            (
                3,
                "Money laundering offence",
                "Money laundering should be a criminal offence covering the widest range of serious "
                "predicate crimes, including tax crimes, so that handling the proceeds of crime can be "
                "prosecuted even when the underlying crime took place abroad.",
            ),
            (
                4,
                "Confiscation and provisional measures",
                "Authorities need powers to identify, trace, freeze, seize and finally confiscate "
                "criminal proceeds and property of equivalent value, without prior notice to the owner "
                "where that is needed to stop the assets disappearing.",
            ),
        ],
    ),
    (
        "C",
        "Terrorist financing and financing of proliferation",
        [
            (
                5,
                "Terrorist financing offence",
                "Funding terrorist acts, terrorist organisations or individual terrorists should be a "
                "crime, even where the money is not linked to a specific attack and even when it comes "
                "from legitimate sources.",
            ),
            (
                6,
                "Targeted financial sanctions related to terrorism and terrorist financing",
                "Countries must freeze, without delay, the funds and assets of people and entities "
                "designated under United Nations Security Council resolutions on terrorism, and make "
                "sure no funds are made available to them.",
            ),
            (
                7,
                "Targeted financial sanctions related to proliferation",
                "The same freeze-without-delay obligation applies to persons designated under UN "
                "resolutions on the proliferation of weapons of mass destruction and its financing.",
            ),
            (
                8,
                "Non-profit organisations",
                "Charities and other non-profit organisations can be misused to raise or move terrorist "
                "money. Countries should apply focused, risk-based oversight to the subset at risk "
                "without disrupting legitimate charitable work.",
            ),
        ],
    ),
    (
        "D",
        "Preventive measures",
        [
            (
                9,
                "Financial institution secrecy laws",
                "Banking secrecy and confidentiality rules must not prevent the implementation of "
                "AML/CFT measures, such as sharing information with authorities or between firms.",
            ),
            (
                10,
                "Customer due diligence",
                "Firms must not keep anonymous accounts. They must identify and verify the customer, "
                "identify the beneficial owner, understand the purpose of the relationship and monitor "
                "it on an ongoing basis. If due diligence cannot be completed the firm should not open "
                "the account and should consider a suspicious transaction report.",
            ),
            (
                11,
                "Record keeping",
                "Transaction records and due diligence records, including account files and business "
                "correspondence, should be kept for at least five years and be available quickly to "
                "the authorities when requested.",
            ),
            (
                12,
                "Politically exposed persons",
                "For foreign politically exposed persons, and for higher-risk domestic ones, firms need "
                "senior management approval for the relationship, must establish source of wealth and "
                "source of funds, and must apply enhanced ongoing monitoring. This also covers family "
                "members and close associates.",
            ),
            (
                13,
                "Correspondent banking",
                "Before providing cross-border correspondent services a bank should gather information "
                "about the respondent bank, assess its AML controls, get senior approval and must not "
                "deal with shell banks.",
            ),
            (
                14,
                "Money or value transfer services",
                "Money transfer providers should be licensed or registered and monitored, including "
                "their agents, and anyone operating without a licence should face sanctions.",
            ),
            (
                15,
                "New technologies",
                "Firms should assess the risks of new products, delivery channels and technologies "
                "before launch. Virtual asset service providers should be licensed or registered and "
                "follow the same preventive measures as other firms.",
            ),
            (
                16,
                "Wire transfers",
                "Payment messages must carry accurate originator and beneficiary information along the "
                "whole payment chain, and banks should monitor for transfers missing that information.",
            ),
            (
                17,
                "Reliance on third parties",
                "A firm may rely on another regulated firm to carry out parts of customer due "
                "diligence, but the relying firm keeps the final responsibility.",
            ),
            (
                18,
                "Internal controls and foreign branches and subsidiaries",
                "Firms need group-wide AML/CFT programmes: compliance management, screening of staff, "
                "ongoing training and an independent audit function, applied to foreign branches too.",
            ),
            (
                19,
                "Higher-risk countries",
                "Firms should apply enhanced due diligence to business relationships and transactions "
                "with people from countries for which the FATF calls for this, proportionate to the risk.",
            ),
            (
                20,
                "Reporting of suspicious transactions",
                "If a firm suspects, or has reasonable grounds to suspect, that funds are the proceeds "
                "of crime or related to terrorist financing, it must report its suspicion promptly to "
                "the financial intelligence unit.",
            ),
            (
                21,
                "Tipping-off and confidentiality",
                "Staff who report suspicions in good faith should be protected from liability, and it "
                "must be prohibited to disclose to the customer or anyone else that a suspicious "
                "transaction report is being filed or considered.",
            ),
            (
                22,
                "Designated non-financial businesses and professions: customer due diligence",
                "Casinos, real estate agents, dealers in precious metals and stones, lawyers, "
                "accountants and company service providers must apply due diligence and record "
                "keeping in the situations where they handle risky transactions.",
            ),
            (
                23,
                "Designated non-financial businesses and professions: other measures",
                "Those businesses and professions should also report suspicious transactions and have "
                "internal controls, subject to legal professional privilege where it applies.",
            ),
        ],
    ),
    (
        "E",
        "Transparency and beneficial ownership",
        [
            (
                24,
                "Transparency and beneficial ownership of legal persons",
                "Companies should not be usable to hide criminals. Accurate and up-to-date information "
                "on who ultimately owns and controls a company should be available to the authorities, "
                "for example through a beneficial ownership register.",
            ),
            (
                25,
                "Transparency and beneficial ownership of legal arrangements",
                "The same applies to trusts and similar arrangements: settlors, trustees, protectors "
                "and beneficiaries should be known to the trustee and available to the authorities.",
            ),
        ],
    ),
    (
        "F",
        "Powers and responsibilities of competent authorities",
        [
            (
                26,
                "Regulation and supervision of financial institutions",
                "Financial institutions should be licensed and supervised for AML/CFT on a risk basis, "
                "and criminals must be prevented from owning or controlling them.",
            ),
            (
                27,
                "Powers of supervisors",
                "Supervisors need powers to inspect firms, compel information and impose a range of "
                "disciplinary and financial sanctions for failures.",
            ),
            (
                28,
                "Regulation and supervision of designated non-financial businesses and professions",
                "Casinos should be licensed and supervised, and other designated businesses and "
                "professions should be monitored by a supervisor or self-regulatory body.",
            ),
            (
                29,
                "Financial intelligence units",
                "Each country should have a financial intelligence unit that receives and analyses "
                "suspicious transaction reports and passes the results to the relevant authorities.",
            ),
            (
                30,
                "Responsibilities of law enforcement and investigative authorities",
                "Designated law enforcement authorities should investigate money laundering and "
                "terrorist financing, including parallel financial investigations to trace assets.",
            ),
            (
                31,
                "Powers of law enforcement and investigative authorities",
                "Investigators need access to records, powers to search and seize, and techniques such "
                "as undercover operations and the ability to identify accounts quickly.",
            ),
            (
                32,
                "Cash couriers",
                "Countries should detect the physical movement of cash and bearer instruments across "
                "borders through a declaration or disclosure system, and be able to stop it.",
            ),
            (
                33,
                "Statistics",
                "Countries should keep statistics on reports received, investigations, prosecutions, "
                "property frozen and confiscated, and cooperation requests, to judge how well the "
                "system works.",
            ),
            (
                34,
                "Guidance and feedback",
                "Authorities should give guidance and feedback that help firms apply the measures and, "
                "in particular, detect and report suspicious transactions.",
            ),
            (
                35,
                "Sanctions",
                "There should be effective, proportionate and dissuasive criminal, civil or "
                "administrative sanctions for firms and their senior managers that fail to comply.",
            ),
        ],
    ),
    (
        "G",
        "International cooperation",
        [
            (
                36,
                "International instruments",
                "Countries should join and fully implement the relevant United Nations conventions on "
                "drugs, organised crime, corruption and the financing of terrorism.",
            ),
            (
                37,
                "Mutual legal assistance",
                "Countries should give the widest possible legal assistance in money laundering and "
                "terrorist financing investigations and prosecutions, quickly and constructively.",
            ),
            (
                38,
                "Mutual legal assistance: freezing and confiscation",
                "Countries should act promptly on foreign requests to identify, freeze, seize and "
                "confiscate criminal property, and may share confiscated assets.",
            ),
            (
                39,
                "Extradition",
                "Money laundering and terrorist financing should be extraditable offences, handled "
                "without undue delay.",
            ),
            (
                40,
                "Other forms of international cooperation",
                "Financial intelligence units, supervisors and law enforcement should exchange "
                "information with their foreign counterparts rapidly and with safeguards.",
            ),
        ],
    ),
]


def fatf_documents() -> list[tuple[str, str]]:
    """One document per FATF group, one `## R.n` section per Recommendation."""
    out = []
    for letter, group, recs in FATF_GROUPS:
        body = [f"{PARAPHRASE_NOTE}"]
        for n, title, text in recs:
            body.append(f"## Recommendation {n}: {title}\n{text}")
        out.append((f"FATF Recommendations {letter}: {group} (paraphrase)", "\n\n".join(body)))
    return out


SAR_GUIDANCE = (
    "Suspicious Activity Reporting Guidance (synthetic)",
    """Internal guidance for writing suspicious activity reports (SARs) at the fictional demo bank.

## When to report
Report when you know or suspect, or have reasonable grounds to suspect, that funds are criminal
proceeds or linked to terrorist financing. Certainty is not required; an unexplained pattern that
fits a known typology is enough to report.

## Timing
Submit the report to the financial intelligence unit as soon as practicable after the suspicion is
formed, and in any case within the escalation timelines of the AML policy. Do not wait for the
investigation of every related account to finish.

## Content of the narrative
Write the narrative in six parts: who (subjects and connected parties), what (the activity and the
transactions), when (dates and period), where (accounts, channels and countries), why (the reason for
suspicion, linked to a typology and to policy) and how (the step-by-step flow of funds). Give amounts,
dates and identifiers for every key transaction.

## Narrative quality
Use plain, factual language. Separate facts from the analyst's opinion. Every statement of fact should
point to the record it comes from. Avoid jargon and internal codes that the financial intelligence
unit would not understand.

## Tipping-off
Never tell the customer, or anyone outside the investigation, that a report has been made or is being
considered. Account actions such as exits must be handled so that they do not alert the customer.

## Continuing activity
If suspicious activity continues after a report, file a follow-up report that refers to the earlier
one and covers the new period.

## Approval and records
Every report is reviewed and approved by the MLRO before submission. Keep the report, the evidence and
the decision rationale for at least five years.""",
)

INVESTIGATION_STEPS = {
    "structuring": "Plot cash deposits against the threshold over 30 days, list the branches used, and "
    "check where the cash went next. Compare with the customer's stated income and cash business.",
    "pass_through": "Compare inbound and outbound totals per 48-hour window, identify the source and "
    "destination parties, and ask whether the account holder has any economic reason to be in the chain.",
    "round_tripping": "Trace the outbound payment to the returning inbound payment, identify the "
    "intermediaries, and check whether the customer controls or is related to them.",
    "mule_network": "Map shared devices, addresses and senders across accounts, check account age and "
    "occupation, and follow the funds to the collector or exchange.",
    "layering_shell": "Check incorporation dates, directors and registered addresses of the companies, "
    "look for circular flows, and test whether the invoiced services are real.",
    "sanctions_exposure": "Compare the full name, date of birth, nationality and identifiers with the "
    "list entry. A true match follows the sanctions procedure (freeze and same-day escalation).",
    "pep_unusual_activity": "Compare the activity with the declared source of wealth, identify the "
    "paying companies and any link to state contracts, and confirm EDD and senior approval are in place.",
    "profile_mismatch": "Compare actual turnover with expected activity and occupation, look for "
    "business-like patterns (many payers, invoices), and consider account renting.",
    "high_risk_geography": "List the jurisdictions involved, check them against the current FATF lists, "
    "and document the business rationale for each payment.",
}

SUPERSEDED_POLICY = (
    "AML Policy: Transaction Monitoring and Escalation, version 0.9 (synthetic, superseded)",
    """## 1. Purpose
Earlier draft of the transaction monitoring policy. Replaced by version 1.0.

## 2. Thresholds
- Cash reporting threshold: 15,000 USD equivalent. Repeated deposits just below this threshold within
  7 days must be reviewed for structuring.
- Pass-through: inbound funds of 50,000 USD or more sent on within 5 days.""",
)
