# 02. Solution Paradigm: Deterministic vs Agentic

## 2.1 Principle
**Use deterministic code wherever the answer is computable; use agents only where judgement, language or open-ended evidence gathering is needed.** In financial crime, regulators expect reproducible, explainable decisions, so the core detection and scoring must be deterministic and testable. LLM agents add value in orchestrating the investigation, reading unstructured documents, connecting evidence and writing narratives.

## 2.2 Decision matrix
| Capability | Approach | Why |
|---|---|---|
| Data ingestion, validation, schema checks | Deterministic | Must be exact and repeatable |
| Rule-based typology detection (structuring thresholds, velocity, round amounts, high-risk countries) | Deterministic | Auditable rules, regulator-familiar |
| Sanctions / PEP screening | Deterministic (fuzzy matching with thresholds) | Reproducible match scores |
| Graph metrics (cycles, fan-in/out, centrality, shortest paths) | Deterministic (NetworkX) | Pure computation |
| Risk score | Deterministic ML (XGBoost) + SHAP | Validated, explainable, versioned |
| Initial triage / routing of obvious cases | Deterministic rules first | Cheap, fast, predictable |
| Choosing which specialist agents to involve for complex cases | Agentic (supervisor) | Depends on the mix of evidence |
| Deciding what extra evidence to fetch | Agentic (bounded) | Open-ended, case-dependent |
| Interpreting unstructured docs (adverse media, KYC notes) | Agentic (LLM) | Language understanding |
| Mapping findings to regulations/typologies | Agentic with RAG | Needs retrieval and reasoning, with citations |
| Writing case summary and SAR narrative | Agentic (LLM) with schema + citations | Language generation |
| Final decision (file SAR, close, escalate) | **Human** | Legal accountability |
| Permissions, allowlists, PII redaction, output validation | Deterministic guardrails | Must never depend on the LLM |

## 2.3 Pattern
```
Alert ──► Deterministic pre-processing (rules, screening, graph metrics, XGBoost score)
              │
              ▼
        Supervisor agent (LangGraph) ──► Investigator + KYC & Screening (bounded, tool allowlists)
              │                               │
              │◄──────── findings + evidence ◄┘
              ▼
        Compliance & Reporting agent (cited) ──► Deterministic validation (schema, citations, PII)
              │
              ▼
        Human approval (interrupt) ──► Audit log ──► Case closed / escalated / SAR drafted
```
Deterministic outputs are written into the shared case state *before* agents run, so agents reason over facts rather than recomputing them.

## 2.4 Guardrail rule
An agent may **propose**; only deterministic code or a human may **commit** a state change that matters (case status, risk tier, filing).
