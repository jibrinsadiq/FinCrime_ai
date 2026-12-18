# 11. Decisions Log

Decisions closed on Day 1 (2026-12-11). Jibrin accepted the recommended option for each item. To change a decision, edit its row and note the date and reason.

| # | Decision | Choice | Reason | Status |
|---|---|---|---|---|
| D1 | LLM provider and models | **OpenAI API direct** (`LLM_PROVIDER=openai`): `gpt-4.1-mini` for agents, `text-embedding-3-small` for embeddings, from Jibrin's `.env`. Still behind the provider-agnostic `LLMClient` interface; unit tests use `mock`. | Keys available (confirmed 2026-12-12) | Closed |
| D2 | Vector DB | **Qdrant** (Docker) locally; Azure AI Search as cloud target | Strong payload filtering for ACL retrieval | Closed |
| D3 | Embeddings | **Same provider as the LLM**; local `bge-small` fallback for `ollama`/`mock` | One set of keys; offline fallback | Closed (follows D1) |
| D4 | SAR / report format | **Generic 5W+H narrative** (who, what, when, where, why, how) + evidence table + citations | Jurisdiction-neutral; can be mapped to a regulator format later | Closed |
| D5 | Agent framework | **LangGraph** | Explicit graph, checkpoints, `interrupt()` for human approval | Closed |
| D6 | Local database | **SQLite** (synthetic source data, cases, audit, checkpoints) | Zero setup; Postgres in cloud | Closed |
| D7 | Graph store | **NetworkX** in memory | Enough for synthetic data; Neo4j optional stretch | Closed |
| D8 | Observability | **Langfuse** (self-hosted) + OpenTelemetry | LLM-aware traces and cost tracking, self-hostable | Closed |
| D9 | Jurisdiction for regulation/policy corpus | **Generic FATF** | Public and jurisdiction-neutral | Closed |
| D10 | Cloud deploy | **Stretch goal** after Day 8 essentials (Azure Container Apps) | Protects the core build | Closed |
| D11 | Local login (mock Entra) | **Streamlit user picker** + locally signed Entra-shaped JWTs | No tenant admin needed; same validation code as real Entra | Closed |
| D13 | Number of agents | **Maximum 4**: Supervisor; Transaction & Network Investigator; KYC & Screening; Compliance & Reporting. See `03_agent_architecture.md` §3.1 | Jibrin's constraint (2026-12-11); fewer handoffs and lower cost | Closed |
| D14 | Day 2 build choices | uv; `src/fincrime/` layout; SQLAlchemy 2.0; two data sizes (small for dev/tests, full via `--size full`); UK-flavoured fake names; generic 10,000 USD cash threshold; template-built documents (no LLM); PyJWT RS256 mock Entra tokens; pytest + ruff; GitHub repo as source of truth | Jibrin, 2026-12-12 | Closed |
| D15 | Day 3 agent build | LangChain `ChatOpenAI` behind `get_chat_model()`; each specialist is a bounded LangGraph tool-calling loop with its allowlist + `submit_findings` (Pydantic schema, deterministic citation validator, max 2 repairs); tools run in-process as the analyst (ABAC + case scoping + audit + idempotency); RapidFuzz screening (threshold 88); rules R1–R6 + X1 round amounts, X2 velocity spike, X3 dormant reactivation; interim keyword search with DOC citations until Day 5; gpt-4.1-mini for all agents; prompts versioned in `prompts/`; mock LLM tests + opt-in live test | Jibrin, 2026-12-13 | Closed |
| D16 | Day 4 orchestration | LLM Supervisor with a strict `route_to_agent` output, one retry, then a deterministic routing table; preprocess → triage → supervisor → parallel Investigator + KYC → supervisor (one follow-up round allowed) → Compliance & Reporting → validate (one repair) → approval `interrupt()` → finalise; LangGraph `SqliteSaver` in its own `checkpoints.db`; fallbacks: secondary model `gpt-4o-mini`, routing table, dead-letter table; `POST /cases/{id}/run` with sync JSON and SSE streaming; routing check: mock test on all golden cases (≥ 90%) plus an opt-in live Supervisor-only run | Built 2026-12-14 with the recommended options; prompt v1.1 after the first live run; live routing 27/27 | Closed |
| D17 | Day 5 hybrid RAG | Qdrant via `qdrant-client`, embedded on disk by default, Docker server when `QDRANT_URL` is set; OpenAI `text-embedding-3-small` with an on-disk embedding cache (offline hashing embedder for tests); BM25 in Python + vector search fused with RRF (k=60); `gpt-4.1-mini` reranker over the top 20 with a deterministic lexical fallback; corpus = our own paraphrase of all 40 FATF Recommendations, typology notes with investigation steps, SAR guidance, synthetic policies (one superseded version), past cases; GraphRAG on the NetworkX graph with `MENTIONED_IN` document nodes, entity linking by id and fuzzy name, `graph_rag_search` tool; ACL pre-filter inside both Qdrant and BM25 from roles, region, business unit and PEP clearance; 66-question eval set with P@K, R@K, MRR, NDCG and an ACL leak check | Jibrin approved all recommended options, 2026-12-15 | Closed |
| D18 | Day 6 risk model + reports | XGBoost on account-months (label = month holds a planted-pattern transaction); 38 transaction, KYC and graph features, nationality/residence excluded (fairness check only); time-based split (train Dec 2025-Jul 2026, test Aug-Nov 2026) with expanding-window CV grid search on AUC-PR; clean alerted account-months as hard negatives (weight 10); tiers calibrated on out-of-fold alert scores (high ~5%, medium ~20% of clean alerts); sanctions match forces high; exact TreeSHAP via XGBoost `pred_contribs` (no `shap` dependency); model per dataset under `data/generated/<size>/models/<version>/` with `meta.json`, SHAP chart and model card (`docs/13_model_card.md` for full); heuristic score kept as fallback. Reports: structured SAR-style report (5W+H, SHAP factors, evidence table, citations, tipping-off banner), Markdown via Jinja2, PDF via fpdf2, `GET /cases/{id}/report` and `fincrime report` | Recommended options built 2026-12-16; tier calibration changed from population FPR to alert-level after the first run flagged every clean golden case | Built, awaiting Jibrin's confirmation |
| D19 | Day 7 governance, eval, approval | `POST /cases/{id}/decision` (approve / reject / more_info) with `Idempotency-Key` and per-recommendation role checks (`approval.py`); four-eyes on SAR drafts via a second `interrupt()` (maker L2/MLRO, checker a different MLRO; deputy MLRO USR-007 added); `more_info` re-runs the specialists once with the reviewer's question; deterministic guardrails (PII redaction by patterns + known names, injection detector wrapping tool results as untrusted, tipping-off / out-of-case / unmasked-name / injection-consistency checks in the validator); 60-attack red team (mock obedient model + live); unauthorised-access matrix with an independent oracle; `fincrime eval --mode mock|live` with thresholds from docs/07, LLM judge, JSON + Markdown report, exit code 1 on gated failure; KYC prompt v1.1 narrows `profile_mismatch`; system card `docs/14_system_card.md` | Recommended options built 2026-12-17 | Built, awaiting Jibrin's confirmation |
| D20 | Second live eval: correctness and evidence coverage | ⭐ A: Compliance names one `primary_typology` (closed cases none), correctness scored on it, all-tags score kept as report-only; `get_transactions` with `account_ids`; counterparties of cited transactions linked as evidence automatically; prompts v1.3 (layering vs round-tripping, evidence selection, solicitor/inheritance flows). B: keep multi-label scoring and only tighten prompts (v1.2 already tried; 50 cases still over-tagged) | A built 2026-12-18 | Built, awaiting Jibrin's confirmation and a live re-run |
| D12 | Day 2 data schema | **Frozen** as in `12_data_schema.md` | Agents, RAG and model all build on it | Closed |

## Designed-for vs mocked in the local build
| Enterprise component | Local build |
|---|---|
| Microsoft Entra ID / MSAL | Mocked: local token issuer with Entra-shaped claims (D11) |
| JWT validation | Implemented (local JWKS) |
| RBAC / ABAC | Implemented |
| Managed identity / service principal | Mocked interface (`.env` creds) |
| Databricks Unity Catalog | Mocked: row filters + column masks in the data-access layer over SQLite |
| ACL retrieval filtering | Implemented (Qdrant payload filter + same rules on the BM25 side, checked to agree) |
| Agent tool allowlists | Implemented |
| Azure Key Vault | Mocked: secrets interface over `.env` |
| Private endpoints / VNet | Designed only (docs + IaC sketch); private docker network locally |
| Audit logging | Implemented |

## Local tech stack
Python 3.11+, FastAPI, Pydantic v2, SQLAlchemy + SQLite, LangGraph, NetworkX, Qdrant, XGBoost + SHAP, Streamlit, Langfuse + OpenTelemetry, pytest, ruff, mypy, Docker Compose, GitHub Actions.
