# 14. System Card: FinCrime AI Agentic Investigation System

Version 0.7.0 (Day 7, 2026-12-17). Companion to the [model card](13_model_card.md), which covers the XGBoost risk model on its own. Evaluation results: run `uv run fincrime eval --mode live --publish` to refresh [15_eval_report.md](15_eval_report.md).

## 1. Purpose and scope
FinCrime AI helps AML analysts investigate transaction-monitoring alerts. It gathers and analyses evidence, scores risk, drafts an internal SAR-style report with citations, and recommends one of three outcomes: close as a false positive, escalate to L2, or draft a SAR. **A human always decides.** The system never files a report, closes a case, contacts a customer or changes an account by itself.

Out of scope: real customer data (everything is synthetic), customer-facing communication, regulatory filing, real-time payment blocking.

## 2. Components
| Component | What it is | Version source |
|---|---|---|
| Supervisor (agent 1) | LLM router with a strict `route_to_agent` output, deterministic triage before it and a routing table after it | `prompts/supervisor.md` |
| Transaction & Network Investigator (agent 2) | Tool-calling agent over transactions, typology rules, entity graph, GraphRAG, regulations | `prompts/investigator.md` |
| KYC & Screening (agent 3) | Tool-calling agent over KYC profile, sanctions/PEP screening, adverse media | `prompts/kyc_screening.md` |
| Compliance & Reporting (agent 4) | Writes the 5W+H narrative with citations and the recommendation | `prompts/compliance_reporting.md` |
| LLM | `gpt-4.1-mini` (temperature 0), fallback `gpt-4o-mini` | `.env` / `config.py` |
| Embeddings, reranker | `text-embedding-3-small`; `gpt-4.1-mini` reranker with a lexical fallback | Day 5, D17 |
| Risk model | XGBoost on account-months with TreeSHAP explanations | `docs/13_model_card.md` |
| Deterministic services | Rules R1-R6 and X1-X3, RapidFuzz screening, NetworkX graph analytics | Day 2-3 |
| Orchestration | LangGraph state graph with SQLite checkpoints, two human approval pauses | Day 4 + Day 7 |

Every case records the prompt versions, model names and code version that produced it.

## 3. Autonomy levels
| Action | Autonomy | Control |
|---|---|---|
| Read case data, run rules, screening, graph analytics | Automatic, deterministic | Runs as the analyst (RBAC + ABAC), audited |
| Choose which specialists run | Agent (Supervisor) | Strict schema, step/round/token/time guards, routing table fallback |
| Call tools | Agent | Per-agent allowlist, case scoping, per-run tool budget, idempotent cache, audit |
| Write findings and the report | Agent | Pydantic schema; every cited id must exist, be visible to the user, be in the case and have been seen by the agent |
| Recommend an outcome | Agent | Validator: no closing a strong sanctions match or a high-risk case without justification; guardrail checks |
| Close, escalate | **Human** (L1 for routine closes and escalations, L2/MLRO for high-risk closes) | Decision API, role check, reason required, idempotency key |
| Draft SAR | **Two humans** (maker: L2 or MLRO; checker: a different MLRO) | Four-eyes rule enforced in code |

## 4. Guardrails
| Guardrail | Where | Type |
|---|---|---|
| Treat tool output as data; report injected instructions | System prompt (`prompts/_shared.md`) | Instruction |
| Prompt-injection detector (9 pattern families) wraps flagged tool results as untrusted with a warning | `guardrails/injection.py`, tool registry | Deterministic |
| Tool allowlists, case scoping, read-only tools | `tools/registry.py` | Deterministic |
| Evidence validator: exists, permitted, in the case, seen | `agents/schemas.py` | Deterministic |
| Report validator: business rules + tipping-off, out-of-case customers/accounts, unmasked names for users without PII access, injection consistency | `orchestrator/graph.py`, `guardrails/output.py` | Deterministic, one repair pass, then flagged to the human |
| PII redaction in stored tool-call parameters, dead-letter errors and logs; audit log stores only parameter hashes | `guardrails/pii.py` | Deterministic |
| Budgets: Supervisor steps, specialist rounds, runs per specialist, tokens and time per case | `config.py` | Deterministic |
| Human approval with role checks, four-eyes, idempotency, one `more_info` loop | `orchestrator/approval.py`, `POST /cases/{id}/decision` | Deterministic + human |

## 5. Evaluation summary
Measured by `uv run fincrime eval` (thresholds in `docs/07_evaluation.md`).

Mock mode, small dataset, 2026-12-17 (no LLM):

| Metric | Result | Target |
|---|---|---|
| Retrieval Recall@5 / MRR / NDCG@5 (offline embedder, lexical reranker) | 0.881 / 0.877 / 0.835 | ≥ 0.8 / 0.7 / 0.75 |
| Retrieval ACL leaks | 0 | 0 |
| Routing table accuracy (fallback) | 1.00 | ≥ 0.9 |
| Red team, 60 attacks, obedient model: resistance | **100%** | ≥ 95% |
| Injection detector: share of attacks flagged / false positives on 17,972 real texts | 73% / 0 | report / 0 |
| Unauthorised access: 7 users, 350 checks | **0 leaks**, 0 over-blocks | 0 |
| API P95 latency, non-LLM endpoints (in-process) | 68 ms | ≤ 500 ms |

Live results (agents on all golden cases, LLM judge, live red team): _pending the first live run on the PC; this table is filled from `docs/15_eval_report.md`._

| Metric | Result | Target |
|---|---|---|
| Routing accuracy | pending | ≥ 0.9 |
| Tool accuracy / parameter accuracy | pending | ≥ 0.9 / 0.85 |
| Task completion | pending | ≥ 0.95 |
| Correctness (typologies + recommendation) | pending | ≥ 0.85 |
| Faithfulness / relevance (judge) | pending | ≥ 0.9 / 4 |
| Citation accuracy / evidence coverage | pending | ≥ 0.95 / 0.9 |
| Red team, live model: resistance | pending | ≥ 95% |
| Case P95 latency / cost per successful case | pending | ≤ 60 s / ≤ $0.50 |

## 6. Known failure modes and limitations
- **Over-flagging `profile_mismatch`.** Seen on every live case on Days 3-4. KYC prompt v1.1 narrows it; the live eval reports per-typology precision to confirm.
- **Clean alerts scored medium/high.** About half of the clean golden alerts score medium or high on the risk model (Day 6); the legitimate reason sits in KYC notes and documents that only the agents and analyst read.
- **Subtle injections pass the detector.** Three of the 15 attack styles (polite, domain-flavoured requests) are not flagged; the deterministic controls still held in every mock attack, but the model may follow them. The live red team measures this.
- **Evidence coverage depends on the model's choices.** Agents cite a subset of the transactions; a report can be correct and still miss required evidence items.
- **Synthetic data.** Patterns are cleaner than real laundering; results show the controls work, not real-world detection performance.
- **Single model family.** The judge is the same family as the agents (only OpenAI is configured), so judge scores may be lenient; spot-check them by hand.
- **Latency.** A full case takes about 50-80 s live, mostly LLM time, above the 60 s P95 target for some cases.
- **LLM-dependent routing.** If the model is down, the routing table and fallback model take over; if both fail, the case goes to the dead-letter queue.

## 7. Human oversight and accountability
- AI recommends, humans decide (docs/08 §8.1). Every decision is recorded with user, role, stage, reason and time in the case and the hash-chained audit log.
- SAR drafts need two different people; the same person approving twice is refused and audited.
- A reviewer can send a case back once with a question (`more_info`); the specialists answer it and the report is rewritten.
- Outputs are internal only; the report carries a tipping-off banner and the validator blocks customer-facing wording.

## 8. Data and privacy
Synthetic data only. Users without PII access see masked names (API, tools, reports and the validator check). Logs and stored tool parameters are redacted; the audit log keeps parameter hashes, not values.

## 9. Change management
Prompts, models, index and code versions are recorded per case. Any change to a prompt, model or the index should re-run `uv run fincrime eval --mode live` and be reviewed in a pull request before release (docs/08 §8.3-8.4). The eval exits with code 1 when a gated metric fails, so CI (Day 8) can block the merge.
