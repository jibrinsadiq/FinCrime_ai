# 01. Business Case

## 1.1 Problem
Bank financial crime (FinCrime) teams are drowning in alerts. Rule-based transaction monitoring typically produces very high false-positive rates (industry figures commonly cited at 90–95%+), and each alert needs an analyst to manually pull transactions, KYC files, sanctions/PEP hits, counterparties and prior cases from several systems before writing a narrative and deciding whether to escalate or file a Suspicious Activity Report (SAR).

Consequences:
- Analyst time is spent gathering evidence rather than judging it.
- Backlogs grow, breaching internal SLAs and regulator expectations.
- Investigation quality varies by analyst; narratives are inconsistent.
- Complex networks (mule rings, layering through shell companies) are missed because single-alert review does not see the graph.

## 1.2 Proposed solution
**FinCrime AI** is a multi-agent investigation assistant. For each alert or case it:
1. Gathers evidence automatically (transactions, KYC, watchlists, network links, documents, policy).
2. Runs specialist analysis (transaction patterns, KYC/CDD, network/graph, regulatory mapping).
3. Scores risk with an explainable ML model (XGBoost + SHAP).
4. Drafts a cited investigation summary and SAR-style narrative.
5. Routes the case to a human analyst who approves, rejects or requests more information.

The AI **recommends**; the human **decides**. No filing or customer action is taken autonomously.

## 1.3 Stakeholders
| Stakeholder | Interest |
|---|---|
| L1/L2 AML analysts | Faster evidence gathering, consistent narratives |
| Investigation team leads / MLRO | Throughput, quality, SLA, defensible decisions |
| Compliance & Risk | Regulatory alignment, auditability |
| Model Risk Management | Validated, explainable, monitored models |
| Information Security | Access control, data protection, auditable AI |
| IT / Platform | Operable, secure, cost-controlled deployment |

## 1.4 KPIs
| KPI | Definition | Baseline (assumed) | Target |
|---|---|---|---|
| Average handling time (AHT) per alert | Minutes from case open to disposition | 45–60 min | ≤ 20 min (−60%) |
| False-positive closure time | Time to close a non-suspicious alert | 30 min | ≤ 10 min |
| True-positive detection (recall) on golden set | Planted patterns correctly flagged | n/a | ≥ 90% |
| Precision of escalations | Escalated cases that are truly suspicious | n/a | ≥ 70% |
| SAR narrative acceptance rate | Drafts approved with minor or no edits | n/a | ≥ 80% |
| Evidence coverage | Required evidence items present in the case file | n/a | ≥ 95% |
| Backlog | Open alerts older than SLA | n/a | −50% |
| Analyst satisfaction | Post-case rating (1–5) | n/a | ≥ 4.0 |
| Cost per investigated case | LLM + infra cost per completed case | n/a | ≤ $0.50 (to confirm) |

Baselines are assumptions for the demo and must be replaced with real measurements in a production pilot.

## 1.5 ROI model (illustrative)
Assumptions (replace with real figures):
- 10,000 alerts/month, 50 min average handling time today.
- Fully loaded analyst cost: $60/hour.
- AI reduces handling time by 60% (to 20 min).

| Item | Monthly |
|---|---|
| Analyst hours today | 10,000 × 50/60 ≈ 8,333 h |
| Analyst hours with AI | 10,000 × 20/60 ≈ 3,333 h |
| Hours saved | ≈ 5,000 h |
| Labour value saved | ≈ $300,000 |
| AI running cost (LLM + infra, assumed $0.50/case + $10k platform) | ≈ $15,000 |
| **Net monthly benefit** | **≈ $285,000** |

Non-financial benefits: lower regulatory risk (fewer missed SARs, better audit trail), consistent quality, faster onboarding of new analysts.

ROI formula used in the eval report: `ROI = (hours_saved × hourly_cost − run_cost − build_cost_amortised) / (run_cost + build_cost_amortised)`.

## 1.6 Success criteria
The project is successful at the end of Day 8 if:
1. **Functional:** an analyst can open a case in the UI, see agent findings, risk score with SHAP, network graph, cited narrative, and approve/reject it.
2. **Detection:** ≥ 90% of planted laundering patterns in the golden dataset are flagged with the correct typology.
3. **Grounding:** ≥ 95% of narrative claims are backed by a valid citation; faithfulness ≥ 0.9.
4. **Routing:** correct agent selection ≥ 90% on the golden routing set.
5. **Security:** 0 unauthorised data accesses in the access-control test suite; ≥ 95% prompt-injection resistance.
6. **Performance:** P95 end-to-end case analysis ≤ 60 s locally.
7. **Operability:** runs with one `docker compose up`; CI runs tests and the eval gate on every push.
8. **Governance:** every user, agent and tool action is in the audit log; no case is closed or filed without human approval.

## 1.7 Requirements

### Functional
| ID | Requirement |
|---|---|
| FR-01 | Ingest alerts/cases and the related customer, account, transaction and KYC data |
| FR-02 | Detect transaction typologies: structuring, rapid movement, round-tripping, high-risk geographies, unusual velocity |
| FR-03 | Screen parties against sanctions and PEP lists, with fuzzy name matching |
| FR-04 | Build and analyse the entity network (fan-in/out, cycles, paths to high-risk entities) |
| FR-05 | Retrieve relevant regulation, policy and typology guidance with citations |
| FR-06 | Produce an explainable risk score (0–100) with top contributing factors |
| FR-07 | Generate a case summary and SAR-style narrative with evidence table and citations |
| FR-08 | Human approval step: approve, reject, request more info, with mandatory reason |
| FR-09 | Case history and audit trail viewable per case |
| FR-10 | Analyst UI: queue, case detail, graph view, explanations, approval |

### Non-functional
| ID | Requirement |
|---|---|
| NFR-01 | Security: authenticated and authorised access on every API; least privilege for agents |
| NFR-02 | Privacy: PII minimised in prompts and logs; redaction in traces |
| NFR-03 | Auditability: immutable log of user, agent, tool and model actions |
| NFR-04 | Explainability: every score and conclusion traceable to evidence |
| NFR-05 | Reliability: retries, timeouts, idempotency, resumable workflows |
| NFR-06 | Performance: P95 ≤ 60 s per case (local), API P95 ≤ 500 ms for non-LLM endpoints |
| NFR-07 | Cost: token budget per case, tracked and alerted |
| NFR-08 | Portability: containerised; local-first, cloud-ready |
| NFR-09 | Testability: unit, integration and evaluation tests in CI |

### Out of scope (8-day build)
- Real customer data (synthetic only).
- Automatic SAR submission to a regulator.
- Real-time streaming ingestion (batch/API only; streaming is a design note).
- Production-grade multi-region HA.
