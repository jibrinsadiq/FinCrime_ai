# FinCrime AI: Daily Progress Log

Enterprise multi-agent financial crime investigation platform, built over 8 days.
Update this file at the end of every working day: tick what was achieved, move anything unfinished to the next day's "Remaining" list, and note blockers and decisions.

**Legend:** `[x]` done · `[ ]` not done · `[~]` partially done · `→` carried over to a later day

## Latest summary

Generated from `CHECKLIST.md`. Tick boxes there, then run `python tools/status.py --write` to refresh this block (or use `tools/status_template.xlsx`).

<!-- STATUS:START -->
_Last generated: 2026-12-13 by `tools/status.py`_

```
OVERALL PROJECT STATUS ..................... 47/105 (45%)

  Day 1  Planning & Architecture ........... 13/13  ✅
  Day 2  Data & FastAPI .................... 22/22  ✅
  Day 3  Specialist Agents ................. 12/12  ✅
  Day 4  Supervisor Orchestration ..........  0/9
  Day 5  Hybrid RAG ........................  0/12
  Day 6  XGBoost Risk + Reports ............  0/9
  Day 7  Governance, Eval, Approval ........  0/11
  Day 8  UI, Docker, CI/CD .................  0/17
  Stretch ..................................  0/6

DAY 3: SPECIALIST AGENTS ................... 12/12 (100%)
  LLM client, state & tool registry ........ 3/3  ✅
  Deterministic services ................... 3/3  ✅
  Specialist agents ........................ 4/4  ✅
  Testing & wrap-up ........................ 2/2  ✅

  Remaining: none, Day 3 complete
  Overall project: 47/105 (45%)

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
**Date:**

### Goal
A LangGraph supervisor that routes cases to the right agents, merges findings and handles failures.

### Planned
- [ ] LangGraph state graph with supervisor node and agent nodes
- [ ] Deterministic triage + LLM routing; routing logged per step
- [ ] Retries with backoff, timeouts, idempotency keys, fallbacks, max-step guard
- [ ] Checkpointing (SQLite locally) so cases resume after failure
- [ ] Routing accuracy check against golden dataset

### Achieved
-

### Remaining
-

### Blockers / Notes
-

---

## Day 5: Hybrid RAG (Vector + GraphRAG)
**Date:**

### Goal
Agents retrieve regulations, policies, typologies and case history with citations and permission filtering.

### Planned
- [ ] Corpus: FATF typologies, internal AML policy, SAR guidance, sample past cases
- [ ] Chunking + embeddings + vector store
- [ ] Hybrid search (BM25 + vector) with reranking
- [ ] GraphRAG over the entity graph (customers, accounts, counterparties, documents)
- [ ] ACL metadata on chunks and retrieval-time filtering
- [ ] Citation format and retrieval eval set (Precision@K, Recall@K, MRR, NDCG)

### Achieved
-

### Remaining
-

### Blockers / Notes
-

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
