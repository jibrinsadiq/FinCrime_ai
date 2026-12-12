# 08. Governance

## 8.1 Principles
1. **Human accountability:** AI recommends, humans decide. No SAR filing, case closure or customer action without a named approver.
2. **Explainability:** every risk score has SHAP factors; every narrative claim has a citation.
3. **Traceability:** every decision can be replayed from the audit log and checkpoints.
4. **Least privilege:** users and agents see only what they are entitled to.
5. **Proportionality:** stronger controls for higher-risk outputs (SAR drafts > summaries).

## 8.2 Human-in-the-loop
| Decision | Who | Control |
|---|---|---|
| Close as false positive | L1 analyst | Approve in UI with reason |
| Escalate to L2 / MLRO | L1/L2 analyst | Approve with reason |
| Draft SAR → submit | MLRO / authorised role | Four-eyes: maker (analyst) + checker (MLRO) |
| Override risk score | L2+ | Override reason mandatory, logged |

Implemented with LangGraph `interrupt()`; decision API requires a role check and idempotency key.

## 8.3 Model risk management
- **Model inventory:** XGBoost model, LLMs (by version), embedding model, reranker, prompts treated as versioned artefacts.
- **Model card** for XGBoost: purpose, data, features, performance, limitations, fairness checks, SHAP summary, owner.
- **System card** for the agentic system: agents, tools, autonomy levels, known failure modes, eval results.
- **Validation before release:** eval gate in CI; significant changes (model, prompt, index) need sign-off.
- **Monitoring:** performance and drift (see `07_evaluation.md` §7.4); re-validation trigger on threshold breach.
- **Fairness:** check outcomes across nationality/geography/segment proxies to avoid discriminatory de-risking; document results.

## 8.4 Prompt and change management
- Prompts stored in the repo (`prompts/`), versioned, reviewed via pull request.
- Each case records prompt versions, model versions, index version, code SHA.
- Rollback: previous prompt/model version can be restored by config.

## 8.5 Guardrails
| Guardrail | Type |
|---|---|
| Input sanitisation: treat documents, memos and media as data, strip/flag instruction-like text | Deterministic + classifier |
| PII redaction in logs/traces | Deterministic (e.g. Presidio) |
| Output schema validation | Deterministic (Pydantic) |
| Citation validation | Deterministic + judge |
| Prohibited content (tipping-off language, customer-facing disclosure of SAR) | Rule + classifier |
| Budget limits (steps, tokens, time) | Deterministic |

## 8.6 Regulatory alignment (reference, not legal advice)
- AML/CFT: FATF Recommendations; local regulator rules (e.g. FinCEN/BSA in US, FCA/JMLSG in UK, CBN in Nigeria; confirm target jurisdiction).
- AI: EU AI Act risk-based obligations where applicable; NIST AI RMF; model risk guidance (e.g. SR 11-7 style).
- Data protection: GDPR / NDPR or local equivalent; data minimisation, retention, access rights.
- **Tipping-off:** SAR existence must never be revealed to the customer; system outputs are internal only.

## 8.7 RACI (simplified)
| Activity | Responsible | Accountable | Consulted | Informed |
|---|---|---|---|---|
| Case decision | Analyst | MLRO | Compliance | Audit |
| Model release | ML engineer | Model owner | Model Risk, Compliance | Ops |
| Prompt change | AI engineer | Product owner | Compliance | Analysts |
| Access policy | Platform/Sec | CISO | Compliance | All users |
