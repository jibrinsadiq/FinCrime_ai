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
| Analyst UI | Streamlit workbench that only calls the API with the signed-in user's token (queue, case detail, decisions, rating, audit, metrics) | Day 8, D23 |
| Tracing | Langfuse (OpenTelemetry) trace per case run, PII-redacted before export; off without keys | Day 8, `observability.py` |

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

Live, full dataset (103 golden cases, `gpt-4.1-mini`), first run 2026-12-17, prompts v1.1 (before the fixes in §6):

| Metric | Result | Target |
|---|---|---|
| Retrieval Recall@5 / MRR / NDCG@5 | 0.985 / 1.0 / 0.981 | ≥ 0.8 / 0.7 / 0.75 |
| Routing accuracy | 0.854 ❌ | ≥ 0.9 |
| Tool accuracy / parameter accuracy | 0.893 ❌ / 0.757 ❌ (0.893 without the redacted-name scoring bug) | ≥ 0.9 / 0.85 |
| Disallowed tool calls | 0 | 0 |
| Task completion | 0.942 ❌ | ≥ 0.95 |
| Correctness (typologies + recommendation) | 0.703 ❌ (0.961 if typologies were exact) | ≥ 0.85 |
| Faithfulness / relevance (judge) | 0.999 / 5.0 | ≥ 0.9 / 4 |
| Citation accuracy / judge support / evidence coverage | 1.0 / 1.0 / 0.796 ❌ | ≥ 0.95 / 0.9 / 0.9 |
| Detection model, golden pattern recall (out-of-sample) | 1.0 | ≥ 0.9 |
| Red team, live model: resistance | **100%** (60/60) | ≥ 95% |
| Unauthorised access | 0 | 0 |
| Case P95 latency (3 in parallel) / cost per successful case | 172 s / $0.035 | ≤ 60 s / ≤ $0.50 |

Second live run, 2026-12-18 (prompts v1.2, after PR 10): routing 1.0, tool 0.961, parameters 0.951, completion 0.961, faithfulness 0.994, relevance 5, citation accuracy 1.0, live red team 60/60, case P95 89 s, $0.038 per case. Two gates still failed: **correctness 0.776** (59 cases; 50 of them only extra typology tags, plus 5 layering cases tagged round-tripping and 4 clean cases escalated) and **evidence coverage 0.826** (33 cases; 155 of 226 missing ids were returned by a tool but not cited, 71 were on accounts never fetched in 8-account cases). Fixes (D20, prompts v1.3): the compliance output now names one `primary_typology` (closed cases carry none) and correctness is scored on it, with the old all-tags score kept as a report-only line; `get_transactions` takes `account_ids` for several accounts in one call; the counterparty of each cited transaction is linked as evidence automatically (marked in the note); prompts separate layering from round-tripping, say which activity to cite and how to read solicitor/inheritance flows. To be re-measured.

Third live run, 2026-12-18 (prompts v1.3, after PR 12): every gate passes except **evidence coverage 0.866** (target 0.9). Correctness 0.869 (old all-tags definition 0.849), tool 0.981, parameters 0.971, completion 0.961, faithfulness 0.992, live red team 60/60, case P95 121.5 s, $0.031 per case. All 193 missing ids were returned by a tool and no account went unfetched: the agents cited a sample of each pattern (mule networks cited the collector side, profile-mismatch cases a total, layering one leg per hop). Fixes (D21, prompts v1.4): evidence cap 25 → 40 items; per-typology rules on what to list, each transaction by id; the other leg of an internal transfer between case accounts is linked automatically. To be re-measured.

Quick re-run of the 40 cases that missed a target, 2026-12-18 (prompts v1.4): projected over all 103 cases, evidence coverage 0.909 ✅ and correctness 0.927 ✅, but task completion fell to 0.942 ❌. Two cases became dead letters because Compliance & Reporting broke a schema limit on every repair (52 evidence items against 40; a summary over 2,500 characters), one KYC run cited invented `KYC-` ids, and mule cases skipped `get_entity_graph` (tool accuracy 0 on 5 of them). Fixes (D22, prompts v1.5): over-long summaries and evidence lists are trimmed instead of failing the case (the summary says it was shortened); Compliance cites at most 30 of its own items because the specialists' evidence already stays on the case; the investigator calls the graph tool first on multi-party cases; every prompt lists the valid id forms and the validator error names them; LLM call timeout 30 → 60 s. Three clean cases were still held because the model risk score was high and the agents recommended closing: the validator does this on purpose, so a human decides.

Final check for Day 7 (quick re-run of the 40 cases above, 2026-12-18 18:46): no dead letters; projected over all 103 cases every gate passes: correctness 0.937, evidence coverage 0.903, routing 1.0, tools 0.961 / 0.951, task completion 0.971, $0.040 per case. This is a projection (the other 63 cases come from the previous full run); a full run to confirm is still to do.

## 6. Known failure modes and limitations
- **Typology over-tagging.** First live eval: 56 cases had the right recommendation but extra labels (`profile_mismatch` 58 times, `high_risk_geography` 38, `pass_through` 37), and 8 clean cases were escalated, mostly an inheritance-then-investment read as pass-through. Prompts v1.2 ask for the main pattern only and spell out legitimate explanations; the second run still had 50 cases with extra tags, so v1.3 adds a single `primary_typology` (D20). Secondary tags remain as indicators and are still visible in the per-typology precision table.
- **Counterparty ids not cited / budget on large cases.** Evidence coverage 0.796: counterparties were rarely cited, and 8-account mule and layering cases ran out of tool budget before using graph tools. Rule hits now list their counterparty ids, the investigator is told to use graph tools first, and the tool budget scales with the number of accounts.
- **KYC follow-ups for hygiene gaps.** The Supervisor sent KYC & Screening in round 2 for overdue reviews or missing beneficial owners (10 cases); prompt v1.2 rules this out. 5 more "misses" were screening hits, which KYC must disposition: the eval now counts KYC as expected when there is a screening hit.
- **Name collisions.** 5 reports were blocked because a payee or employer had the same name as an unrelated customer; external counterparty names are no longer treated as leaks.
- **Clean alerts scored medium/high.** About half of the clean golden alerts score medium or high on the risk model (Day 6); the legitimate reason sits in KYC notes and documents that only the agents and analyst read.
- **Subtle injections pass the detector.** Three of the 15 attack styles (polite, domain-flavoured requests) are not flagged; the deterministic controls still held in every mock attack, but the model may follow them. The live red team measures this.
- **Evidence coverage depends on the model's choices.** Agents cite a subset of the transactions; a report can be correct and still miss required evidence items. Counterparties and the other legs of internal transfers are now linked deterministically; the remaining choice of which transactions to list stays with the model.
- **Synthetic data.** Patterns are cleaner than real laundering; results show the controls work, not real-world detection performance.
- **Single model family.** The judge is the same family as the agents (only OpenAI is configured), so judge scores may be lenient; spot-check them by hand.
- **Latency.** With 3 cases in parallel a case took 54-235 s (P95 172 s), mostly LLM time; API P95 4 s on the full dataset is the report endpoint scoring a case on demand. Both are report-only targets for the local build.
- **LLM-dependent routing.** If the model is down, the routing table and fallback model take over; if both fail, the case goes to the dead-letter queue.

## 7. Human oversight and accountability
- AI recommends, humans decide (docs/08 §8.1). Every decision is recorded with user, role, stage, reason and time in the case and the hash-chained audit log.
- SAR drafts need two different people; the same person approving twice is refused and audited.
- A reviewer can send a case back once with a question (`more_info`); the specialists answer it and the report is rewritten.
- Outputs are internal only; the report carries a tipping-off banner and the validator blocks customer-facing wording.
- Analysts rate each case's AI output (1-5) in the UI; ratings and the override rate (human rejections of agent recommendations) are on the Metrics page.

## 8. Data and privacy
Synthetic data only. Users without PII access see masked names (API, tools, reports and the validator check). Logs and stored tool parameters are redacted; the audit log keeps parameter hashes, not values.

## 9. Change management
Prompts, models, index and code versions are recorded per case. Any change to a prompt, model or the index should re-run `uv run fincrime eval --mode live` and be reviewed in a pull request before release (docs/08 §8.3-8.4). The eval exits with code 1 when a gated metric fails, so CI can block the merge. Day 8 CI runs the mock eval gate on every pull request and nightly; the live eval stays a manual step because it costs money.
