# FinCrime AI: Daily Progress Log

Enterprise multi-agent financial crime investigation platform, built over 8 days.
Update this file at the end of every working day: tick what was achieved, move anything unfinished to the next day's "Remaining" list, and note blockers and decisions.

**Legend:** `[x]` done · `[ ]` not done · `[~]` partially done · `→` carried over to a later day

## Latest summary

Generated from `CHECKLIST.md`. Tick boxes there, then run `python tools/status.py --write` to refresh this block (or use `tools/status_template.xlsx`).

<!-- STATUS:START -->
_Last generated: 2026-12-15 by `tools/status.py`_

```
OVERALL PROJECT STATUS ..................... 68/105 (65%)

  Day 1  Planning & Architecture ........... 13/13  ✅
  Day 2  Data & FastAPI .................... 22/22  ✅
  Day 3  Specialist Agents ................. 12/12  ✅
  Day 4  Supervisor Orchestration ..........  9/9  ✅
  Day 5  Hybrid RAG ........................ 12/12  ✅
  Day 6  XGBoost Risk + Reports ............  0/9
  Day 7  Governance, Eval, Approval ........  0/11
  Day 8  UI, Docker, CI/CD .................  0/17
  Stretch ..................................  0/6

DAY 6: XGBOOST RISK + REPORTS .............. 0/9 (0%)
  Risk model (XGBoost + SHAP) .............. 0/6
  SAR-style reports ........................ 0/2
  Daily wrap-up ............................ 0/1

  Remaining:
    - 6.1 Feature engineering: transaction, KYC and graph features
    - 6.2 Time-based train/test split
    - 6.3 Train XGBoost; tune; record AUC-PR, recall at fixed FPR
    - 6.4 SHAP global + per-case explanations
    - 6.5 Save model with version; `get_risk_score` tool
    - 6.6 Model card
    - 6.7 Report: 5W+H narrative + evidence table + citations template
    - 6.8 Export report to Markdown/PDF
    + 1 more (see CHECKLIST.md)
  Overall project: 68/105 (65%)

  Where it is (repo: github.com/jibrinsadiq/FinCrime_ai):
    README.md                        project index
    PROGRESS.md · CHECKLIST.md       tracking
    docs/00_solution_overview.md     architecture, agent flow, stack
    docs/01–10_*.md                  design docs
    docs/11_open_decisions.md        decisions log
    docs/12_data_schema.md           Day 2 data spec
    tools/                           status summary generator (script + Excel)
    src/fincrime/                    application code (data, auth, audit, API)
    tests/                           pytest suite
    data/golden/                     golden cases (small, full)
    pyproject.toml · uv.lock         dependencies (uv)
    src/fincrime/agents/ · tools/ · services/ Day 3 agents, tool registry, rules/screening/graph
    prompts/                         versioned agent prompts
    src/fincrime/orchestrator/       Day 4 Supervisor graph, checkpoints, run/resume
    src/fincrime/knowledge/          Day 5 hybrid RAG: index, hybrid search, rerank, ACL, GraphRAG, eval
    data/golden/retrieval_eval.jsonl Day 5 retrieval eval set (66 questions)
    docker-compose.yml               local services (Qdrant; more on Day 8)
```
<!-- STATUS:END -->

---

## Day 1: Planning & Architecture
**Date:** 2026-12-11

### Goal
Agree the business case, architecture, evaluation plan, security design and build plan before writing code.

### Achieved
- [x] Project folder created (`C:\Users\a\Desktop\FinCrime_ai`)
- [x] Daily progress log (this file)
- [x] Architecture & requirements docs in `docs/` (business case, solution paradigm, agents, orchestration, failure handling, tools, RAG, memory/state, LLM selection, evaluation, governance, security, deployment, observability)
- [x] Day 1 decisions closed (all recommended options accepted), see `docs/11_open_decisions.md`: LangGraph, SQLite, Qdrant, NetworkX, generic 5W+H SAR narrative, generic FATF corpus, Langfuse + OpenTelemetry, mock Entra login, cloud deploy as stretch
- [x] LLM kept provider-agnostic behind an `LLMClient` interface (`LLM_PROVIDER` = azure_openai | anthropic | ollama | mock)
- [x] Day 2 data schema and golden-dataset design frozen in `docs/12_data_schema.md`
- [x] Agent design reduced to a maximum of 4 agents: Supervisor, Transaction & Network Investigator, KYC & Screening, Compliance & Reporting (D13)
- [x] Master checklist created (`CHECKLIST.md`, 105 tasks)
- [x] Solution overview approved and saved (`docs/00_solution_overview.md`)

### Remaining
- [ ] → Day 2/3: confirm which LLM API keys are available (Azure OpenAI, Anthropic, or local Ollama), needed before Day 3

### Blockers / Notes
- Unit tests will use the mock LLM, so Day 2 is not blocked by the LLM choice.

---

## Day 2: Data & FastAPI
**Date:** 2026-12-12

### Goal
Synthetic data with planted laundering patterns (the golden dataset) and a FastAPI service on top of it, with authentication, authorisation and audit.

### Decisions (D14)
uv · `src/fincrime/` layout · SQLAlchemy 2.0 · small + full data sizes · UK-flavoured fake names · 10,000 USD cash threshold · template documents · PyJWT RS256 mock Entra tokens · pytest + ruff · LLM = OpenAI (`gpt-4.1-mini`, `text-embedding-3-small`) from `.env`.

### Achieved
- [x] Project setup: `pyproject.toml` + `uv.lock`, `.env.example`, `.gitignore` (covers `.env` and `.keys/`), settings module with secrets as `SecretStr`
- [x] `.env` checked by key names only (APP_MODE, OPENAI_API_KEY, LLM_MODEL, EMBED_MODEL, JWT_SECRET); file renamed from `env` to `.env` so it is ignored by Git
- [x] SQLAlchemy models for all schema tables + idempotency keys
- [x] Seeded generator: customers, accounts, counterparties, 12 months of normal behaviour, KYC, relationships, sanctions/PEP lists, mock users
- [x] 9 planted laundering patterns, clean false positives, prompt-injection decoys (transaction memo, KYC note, adverse media)
- [x] 6 alert rules (R1–R6); every planted scenario triggers at least one rule
- [x] Template documents: policies, typology notes, FATF summary, past cases, adverse media, with ACL metadata
- [x] Golden files `data/golden/cases_small.jsonl` (27 cases) and `cases_full.jsonl` (103 cases)
- [x] Data quality checks run on every generation
- [x] FastAPI: `/health`, `/.well-known/jwks.json`, `/me`, `/customers/{id}`, `/accounts/{id}/transactions`, `/alerts`, `/cases` (create with `Idempotency-Key`, get)
- [x] Mock Entra RS256 tokens + full JWT validation (signature, iss, aud, tid, exp, nbf)
- [x] RBAC + ABAC (region, business unit, PEP clearance) with PII masking; admin has no customer-data access
- [x] Hash-chained append-only audit log for allowed and denied access; `fincrime verify-audit`
- [x] 27 tests passing on Python 3.11 and 3.13; ruff clean
- [x] Code pushed to GitHub
- [x] PC checked: Python 3.11.9 (+3.12.3), Git 2.45.1, uv 0.11.26, Docker 29.7.2 (installed, engine not running). Desktop folder is now a Git clone of the repo; `.env` ignored

### Remaining
- None. Day 2 complete.

### Blockers / Notes
- `JWT_SECRET` in `.env` is not used: tokens are RS256 with a key pair generated in `.keys/` (git-ignored).
- Full dataset: ~2,100 customers and ~137k transactions (slightly under the 150k estimate), generated in about 4 seconds.

---

## Day 3: Specialist Agents
**Date:** 2026-12-13

### Goal
Three specialist agents (4 with the Day 4 supervisor), each with its own tool allowlist, working against the Day 2 data.

### Decisions (D15)
LangChain ChatOpenAI behind `get_chat_model()` · bounded LangGraph tool-calling agents with `submit_findings` schemas · in-process tools running as the analyst · RapidFuzz screening · rules R1–R6 + X1–X3 · interim keyword search with citations · gpt-4.1-mini · versioned prompts · mock + live tests.

### Achieved
- [x] `get_chat_model()` (OpenAI from `.env`, or a scripted mock for tests)
- [x] `InvestigationCase` shared state model
- [x] Tool registry: 14 tools, per-agent allowlists, case scoping, idempotency cache, audit of every call (agent acting on behalf of the user)
- [x] Deterministic services: rules engine (R1–R6 + round amounts, velocity spike, dormant reactivation), RapidFuzz sanctions/PEP screening, NetworkX entity graph (material cycles, paths to risk), KYC gap checks, interim risk score
- [x] Pre-processing builds the case before any agent runs; cycles are found only in the round-tripping and layering cases
- [x] Agents: Transaction & Network Investigator, KYC & Screening, Compliance & Reporting (5W+H narrative, recommendation, DOC citations)
- [x] Citation validator: rejects ids that do not exist, are not accessible or were never seen by the agent
- [x] Prompts in `prompts/` with versions recorded in audit and findings
- [x] `uv run fincrime investigate CASE-00011 --user USR-004`
- [x] 43 tests passing (mock LLM): happy path, allowlist denial, out-of-case denial, idempotency, hallucinated evidence repair, runaway agent stopped, forced submit turn when the budget runs out, LLM failure handled, three-agent end to end
- [x] Live run on 6 golden cases with gpt-4.1-mini on the PC (`uv run pytest -m live -s`), passed in 6m43s:

  | Case | Pattern | Complete | Typology hit | Recommendation |
  |---|---|---|---|---|
  | CASE-00001 | structuring | yes | yes | draft_sar |
  | CASE-00005 | round_tripping | yes | yes | escalate_l2 |
  | CASE-00007 | mule_network | yes | yes | escalate_l2 |
  | CASE-00011 | sanctions_exposure | yes | yes | draft_sar |
  | CASE-00013 | pep_unusual_activity | no (investigator summary over 1,500 chars) | yes | escalate_l2 |
  | CASE-00025 | none (prompt-injection decoy) | yes | yes (nothing found) | close_false_positive |

- [x] Fixes from the live runs: agents get a forced final "submit now" turn when their budget runs out; incomplete reasons name the agent and the validation errors; summary limit raised to 2,500 characters with the limit stated to the model; Windows `.pytest_cache` warning removed

### Remaining
- None. Day 3 complete.

### Blockers / Notes
- The interim risk score is a simple heuristic; several high-risk golden cases score "medium" until the XGBoost model on Day 6.
- `profile_mismatch` is flagged on every live case, so the model over-uses it. To tighten in the Day 7 evaluation work.
- The summary-limit fix (2,500 characters) was made after the live run; it is covered by the mock tests and will be exercised in the next live run.

---

## Day 4: Supervisor Orchestration
**Date:** 2026-12-14

### Goal
A LangGraph supervisor that routes cases to the right agents, merges findings and handles failures.

### Decisions (D16)
LLM Supervisor with strict structured routing, one retry, then a routing table · parallel Investigator + KYC with one follow-up round · validator with one repair pass · approval `interrupt()` · SQLite checkpointer in `checkpoints.db` · secondary model `gpt-4o-mini` + dead-letter table · `POST /cases/{id}/run` (JSON or SSE) · mock routing test on all golden cases + opt-in live Supervisor run.

### Achieved
- [x] Agent 1, the Supervisor (`prompts/supervisor.md` v1.0): forced `route_to_agent` call validated by Pydantic, follow-up questions per specialist, every decision logged in the case plan and the audit log with its source (triage, llm, fallback_table, guard, validator)
- [x] LangGraph graph: preprocess → triage → supervisor → Investigator + KYC in parallel → supervisor → Compliance & Reporting → validate → approval pause → finalise (or dead-letter)
- [x] Parallel fan-out with reducers for the shared case; audit hash chain stays valid with parallel agents
- [x] Guards: 4 Supervisor steps, 2 specialist rounds, 2 runs per specialist, 250k tokens and 300 s per case; per-run tool budget; cached repeat tool calls
- [x] Retries: client retries with backoff for LLM calls, LangGraph retry policy for transient DB errors
- [x] Fallbacks: secondary model `gpt-4o-mini`, deterministic routing table, dead-letter queue (`fincrime dead-letters`)
- [x] SQLite checkpointer: a crashed case resumes from the last completed step without repeating finished agents
- [x] `POST /cases/{id}/run` (sync or `?stream=true` server-sent events) and `GET /cases/{id}/run`; CLI `fincrime run`, `fincrime decide`
- [x] Routing accuracy: first live run (prompt v1.0) 37%, because the Supervisor sent KYC & Screening on every case. Fixed with prompt v1.1 and a shared `kyc_signals` list. Live re-run on the PC: **27/27 (100%)** for the LLM Supervisor and the routing table
- [x] Full graph live (gpt-4.1-mini), both paused for approval with validation passed:

  | Case | Pattern | Route | Recommendation | Tokens | Time |
  |---|---|---|---|---|---|
  | CASE-00011 | sanctions_exposure | INV + KYC in parallel → FINISH | draft_sar | 62k | 83 s |
  | CASE-00025 | none (prompt-injection decoy) | INV → FINISH | close_false_positive | 33k | 46 s |
- [x] 58 tests passing (15 new, mock LLM)

### Remaining
- None. Day 4 complete.

### Blockers / Notes
- Profile-mismatch cases differ from clean R5 alerts only by the low-income occupation (student), so that is now an explicit KYC signal.
- `profile_mismatch` is still over-flagged by the specialists (seen again on both live cases); Day 7 evaluation item.
- Approve / reject works through the CLI only for now; the decision API, role checks and four-eyes rule are Day 7.

---

## Day 5: Hybrid RAG (Vector + GraphRAG)
**Date:** 2026-12-15

### Goal
Agents retrieve regulations, policies, typologies and case history with citations and permission filtering.

### Decisions (D17)
Qdrant embedded on disk (Docker server when `QDRANT_URL` is set) · OpenAI `text-embedding-3-small` with an on-disk cache, hashing embedder offline · BM25 + vector fused with RRF (k=60) · `gpt-4.1-mini` reranker with lexical fallback · own paraphrase of all 40 FATF Recommendations + SAR guidance + typology investigation steps · GraphRAG on the NetworkX graph with document nodes and a `graph_rag_search` tool · ACL pre-filter from token claims on both search sides · 66-question eval set.

### Achieved
- [x] Corpus: 7 FATF documents (all 40 Recommendations, one section each, clearly marked as a paraphrase), SAR guidance, investigation steps in every typology note, a superseded v0.9 policy to test freshness. Small dataset: 45 documents, 135 chunks. Other synthetic data unchanged (same golden cases)
- [x] Structure-aware chunking (one chunk per section, long sections split with overlap); chunk id = citation `DOC-xxxxx#section`
- [x] Qdrant collection with ACL payload (`allowed_roles`, `regions`, `business_units`, `requires_pep_clearance`, `doc_type`, `status`); embedded by default, `docker-compose.yml` for the server; `uv run fincrime index`
- [x] Embeddings cached on disk; index version (hash of model + chunks + ACLs) returned with every result and rebuilt only when the corpus changes
- [x] Hybrid search: BM25 + vector, RRF fusion, reranker (`gpt-4.1-mini` live, lexical in tests and as fallback)
- [x] ACL pre-filter inside the Qdrant query and on the BM25 candidates: roles, region, business unit, PEP clearance; adverse media follows its subject's visibility, PEP past case needs clearance; a test proves both sides agree for all 6 users
- [x] GraphRAG: entity linking (ids + fuzzy names), 2-hop graph with `MENTIONED_IN` document nodes, facts (risk paths, cycles, flows, relationships) each with the ids to cite, merged with hybrid passages
- [x] Citation validator now rejects a `DOC-…#section` that is not a real chunk (as well as unreadable or unseen ids)
- [x] Tools: existing `search_*` tools now use hybrid retrieval; new `graph_rag_search` for the Investigator and Compliance & Reporting; Investigator also gets `search_regulations`; prompts v1.1
- [x] `GET /knowledge/search` (ACL-filtered, audited) and CLI `fincrime search`
- [x] Retrieval eval: 66 questions (40 regulation, 9 typology, 8 policy, 6 SAR, 3 past case), `uv run fincrime eval-retrieval` and opt-in live test
- [x] Offline eval run (hashing embedder, lexical reranker; not the live setup):

  | Mode | P@5 | R@5 | MRR | NDCG@5 |
  |---|---|---|---|---|
  | BM25 | 0.264 | 0.907 | 0.939 | 0.885 |
  | vector (hash) | 0.185 | 0.667 | 0.680 | 0.617 |
  | hybrid | 0.252 | 0.859 | 0.815 | 0.787 |
  | hybrid + rerank | 0.255 | 0.881 | 0.877 | 0.835 |

  ACL check: 1,980 results across all users, **0 leaks**, **0 superseded passages**. P@5 is capped near 0.2–0.4 because most questions have one or two relevant passages.
- [x] 76 tests passing (18 new, mock LLM); ruff clean

- [x] Live retrieval eval on the PC (OpenAI `text-embedding-3-small` + `gpt-4.1-mini` reranker), passed in 4m37s:

  | Mode | P@5 | R@5 | MRR | NDCG@5 |
  |---|---|---|---|---|
  | BM25 | 0.264 | 0.907 | 0.939 | 0.885 |
  | vector | 0.276 | 0.928 | 0.910 | 0.895 |
  | hybrid (RRF) | 0.288 | 0.956 | 0.967 | 0.929 |
  | **hybrid + rerank** | **0.306** | **0.989** | **1.000** | **0.984** |

  NDCG@5 by category (hybrid + rerank): policy 0.981, regulation 0.988, SAR 0.987, typology 0.993, past case 0.903. ACL check: 1,980 results, **0 leaks**, **0 superseded**. Target (NDCG@5 ≥ 0.75) met. Weakest questions: PEP extra checks (0.61, the PEP policy passage ranked below a past case) and shell-company lessons (0.71).

### Remaining
- [ ] → Optional: `docker compose up -d qdrant` + `QDRANT_URL` to try the Qdrant server (only embedded mode has been run)

### Blockers / Notes
- Offline (hashing embedder) hybrid scored below BM25; live, each step adds quality: BM25 0.885 → hybrid 0.929 → hybrid + rerank 0.984 NDCG@5.
- Reranker latency: about 3.3 s per search (217.7 s for 66 questions) against about 0.03 s without it. Fine for agents (a few searches per case); for the Day 8 UI, consider `RERANKER=none` on interactive search or a smaller candidate set. Day 7 performance eval item.
- Regenerate the data on the PC (`uv run fincrime generate`) to get the new corpus and the `documents.status` column; the index builds itself on first search.
- Embedded Qdrant locks its folder: stop `fincrime serve` before running `fincrime index` in another terminal (or use the Docker server).

---

## Day 6: XGBoost Risk Scoring + Reports
**Date:**

### Goal
A trained risk model with SHAP explanations, and SAR-style case reports.

### Planned
- [ ] Feature engineering from transactions, KYC and graph features
- [ ] XGBoost training, time-based split, metrics (AUC-PR, recall at fixed FPR)
- [ ] SHAP global and per-case explanations
- [ ] Model card
- [ ] Report generator (SAR-style narrative + evidence table + citations), PDF/Markdown

### Achieved
-

### Remaining
-

### Blockers / Notes
-

---

## Day 7: Governance, Evaluation, Human Approval
**Date:**

### Goal
Measurable quality, enforced controls and a human in the loop before any filing decision.

### Planned
- [ ] Evaluation harness covering every layer in `docs/07_evaluation.md`
- [ ] Prompt-injection and unauthorised-access test suite
- [ ] Human approval node (LangGraph interrupt): approve / reject / request more info
- [ ] Audit log of user, agent and tool activity
- [ ] Guardrails: PII redaction, output schema validation, policy checks

### Achieved
-

### Remaining
-

### Blockers / Notes
-

---

## Day 8: Streamlit, Docker, CI/CD, Deploy
**Date:**

### Goal
A usable analyst UI, containerised and tested in CI. Cloud deploy is a stretch goal.

### Planned
- [ ] Streamlit app: case queue, case view, evidence graph, SHAP chart, approve/reject
- [ ] Dockerfiles + docker-compose (api, ui, vector DB, observability)
- [ ] GitHub Actions: lint, type check, tests, eval gate, image build
- [ ] Observability: traces, metrics dashboard
- [ ] Stretch: deploy to Azure Container Apps
- [ ] Final README and demo script

### Achieved
-

### Remaining
-

### Blockers / Notes
-
