# FinCrime AI: Master Checklist (start to finish)

Tick items as they are done (`[x]`). Then run `python tools/status.py --write` to refresh the summary in `PROGRESS.md`.

Format rules (the script relies on them): days are `## Day N: Title`, task groups are `### Group name`, an optional `> note: text` line under a group shows next to an unfinished group, tasks are `- [ ]` / `- [x]` / `- [~]` (partly done counts as not done).

---

## Day 1: Planning & Architecture

### Project setup
- [x] 1.1 Create project folder
- [x] 1.2 Create daily progress log (`PROGRESS.md`)
- [x] 1.10 Master checklist (this file)

### Business case & requirements
- [x] 1.3 Business case: problem, KPIs, ROI, success criteria, requirements

### Architecture (paradigm, agents, RAG/LLM)
- [x] 1.4 Solution paradigm: deterministic vs agentic vs human
- [x] 1.5 Agent architecture: 4 agents, autonomy, orchestration, failure handling, tools
- [x] 1.6 RAG, memory/state, LLM selection docs

### Evaluation, governance & security
- [x] 1.7 Evaluation, governance, security, deployment and observability docs

### Solution overview (diagrams, approval)
- [x] 1.11 Approve solution overview: system architecture, agent flow, tech stack diagrams
- [x] 1.12 Write approved overview into `docs/00_solution_overview.md`

### Decisions & data design
- [x] 1.8 Close design decisions D1–D13 (decisions log)
- [x] 1.9 Freeze Day 2 data schema and golden-dataset design
- [x] 1.13 Confirm LLM API keys (OpenAI keys in .env, confirmed Day 2)

---

## Day 2: Data & FastAPI

### Environment & repo setup
- [x] 2.1 Install Python 3.11+ (via uv), Git, Docker Desktop, VS Code on your PC
- [x] 2.2 Create repo skeleton: `src/`, `tests/`, `data/`, `docs/`, `prompts/`, `infra/`
- [x] 2.3 `pyproject.toml` with pinned dependencies; virtual environment
- [x] 2.4 `.env.example`, `.gitignore`, config module (pydantic-settings)
- [x] 2.5 Initialise Git repo and first commit (optional: GitHub repo)

### Synthetic data & golden dataset
- [x] 2.6 SQLAlchemy models for all tables in `12_data_schema.md`
- [x] 2.7 Generator: customers, accounts, counterparties (seeded)
- [x] 2.8 Generator: normal transaction behaviour
- [x] 2.9 Generator: KYC profiles, relationships, watchlists, mock users
- [x] 2.10 Plant the 9 laundering patterns with labels
- [x] 2.11 Plant prompt-injection decoys and clean false-positive cases
- [x] 2.12 Generate alerts from simple rules
- [x] 2.13 Synthetic documents: adverse media, internal policy, past cases
- [x] 2.14 Write golden file `data/golden/cases.jsonl`
- [x] 2.15 Data quality checks (row counts, labels hidden from API)

### API, auth & audit
- [x] 2.16 FastAPI app with `/health`
- [x] 2.17 Mock token issuer + JWT validation dependency
- [x] 2.18 RBAC/ABAC policy module with row filters and PII masks
- [x] 2.19 Endpoints: `/customers/{id}`, `/accounts/{id}/transactions`, `/alerts`, `/cases` (create/get)
- [x] 2.20 Audit log writer (append-only, hash chain)
- [x] 2.21 Tests: generator, auth, policy, endpoints

### Daily wrap-up
- [x] 2.22 Update PROGRESS.md

---

## Day 3: Specialist Agents

### LLM client, state & tool registry
- [x] 3.1 `LLMClient` interface + mock provider + chosen real provider
- [x] 3.2 `InvestigationCase` state model (Pydantic)
- [x] 3.3 Tool registry with schemas, per-agent allowlists, idempotency keys

### Deterministic services
- [x] 3.4 Deterministic services: typology rules engine
- [x] 3.5 Deterministic services: sanctions/PEP fuzzy screening
- [x] 3.6 Deterministic services: NetworkX graph build + metrics (cycles, fan-in/out, paths to risk)

### Specialist agents
- [x] 3.7 Agent 2: Transaction & Network Investigator (prompt + tools)
- [x] 3.8 Agent 3: KYC & Screening (prompt + tools)
- [x] 3.9 Agent 4: Compliance & Reporting (first version, without full RAG)
- [x] 3.10 Prompts versioned in `prompts/`

### Testing & wrap-up
- [x] 3.11 Per-agent tests on golden cases (mock + real LLM)
- [x] 3.12 Update PROGRESS.md

---

## Day 4: Supervisor Orchestration

### Supervisor & LangGraph flow
- [x] 4.1 Agent 1: Supervisor with structured routing output
- [x] 4.2 LangGraph graph: preprocess → triage → supervisor → specialists → compliance & reporting → validate → approval → finalise
- [x] 4.3 Parallel fan-out for Investigator + KYC & Screening

### Reliability (retries, fallbacks, checkpoints)
- [x] 4.4 Retries with backoff, timeouts, budgets (steps, tokens, time)
- [x] 4.5 Fallbacks: secondary model, deterministic routing table, dead-letter queue
- [x] 4.6 SQLite checkpointer; resume a crashed case

### API, routing check & wrap-up
- [x] 4.7 `/cases/{id}/run` endpoint (sync + streaming status)
- [x] 4.8 Routing accuracy check on golden set (live Supervisor 27/27, routing table 27/27)
- [x] 4.9 Update PROGRESS.md

---

## Day 5: Hybrid RAG

### Corpus & indexing
- [x] 5.1 Corpus: FATF typologies/recommendations (public), synthetic policy, past cases
- [x] 5.2 Qdrant in Docker; collection with ACL payload fields
- [x] 5.3 Structure-aware chunking + metadata
- [x] 5.4 Embeddings + indexing job

### Retrieval (hybrid, rerank, ACL, GraphRAG)
- [x] 5.5 BM25 + vector hybrid search with RRF fusion
- [x] 5.6 Reranker
- [x] 5.7 ACL pre-filter from user token claims
- [x] 5.8 GraphRAG: entity linking + neighbourhood context

### Citations & agent integration
- [x] 5.9 Citation format and citation validator
- [x] 5.10 Wire RAG tools into Compliance & Reporting and Investigator

### Retrieval evaluation & wrap-up
- [x] 5.11 Retrieval eval set (50+ questions) and Precision@K, Recall@K, MRR, NDCG
- [x] 5.12 Update PROGRESS.md

---

## Day 6: XGBoost Risk + Reports

### Risk model (XGBoost + SHAP)
- [x] 6.1 Feature engineering: transaction, KYC and graph features
- [x] 6.2 Time-based train/test split
- [x] 6.3 Train XGBoost; tune; record AUC-PR, recall at fixed FPR
- [x] 6.4 SHAP global + per-case explanations
- [x] 6.5 Save model with version; `get_risk_score` tool
- [x] 6.6 Model card

### SAR-style reports
- [x] 6.7 Report: 5W+H narrative + evidence table + citations template
- [x] 6.8 Export report to Markdown/PDF

### Daily wrap-up
- [x] 6.9 Update PROGRESS.md

---

## Day 7: Governance, Eval, Approval

### Human approval
- [x] 7.1 Human approval node (LangGraph interrupt) + `/cases/{id}/decision` with role check + idempotency key
- [x] 7.2 Four-eyes rule for SAR drafts (analyst + MLRO)

### Guardrails & security tests
- [x] 7.3 Guardrails: PII redaction, output schema validation, tipping-off check
- [x] 7.4 Prompt-injection defences + red-team test suite
- [x] 7.5 Unauthorised-access test matrix (roles × attributes)

### Evaluation harness
- [x] 7.6 Eval harness: retrieval, generation, citations
- [x] 7.7 Eval harness: routing, tool calling, task completion
- [x] 7.8 Eval harness: security, performance (P50/P95), cost per successful task
- [x] 7.9 Eval report (JSON + Markdown) with thresholds

### System card & wrap-up
- [x] 7.10 System card for the agentic system
- [x] 7.11 Update PROGRESS.md

---

## Day 8: UI, Docker, CI/CD

### Streamlit UI
- [x] 8.1 Login (mock Entra user picker)
- [x] 8.2 Case queue page
- [x] 8.3 Case detail: findings, risk score + SHAP chart, network graph, cited report
- [x] 8.4 Approve / reject / more-info with reason; satisfaction rating
- [x] 8.5 Audit trail view

### Containers & observability
- [x] 8.6 Dockerfiles (api, ui), non-root, multi-stage
- [x] 8.7 docker-compose: api, ui, qdrant, langfuse
- [x] 8.8 Langfuse + OpenTelemetry tracing wired in
- [x] 8.9 Metrics/cost dashboard

### CI/CD
- [x] 8.10 GitHub Actions: ruff, mypy, pytest
- [x] 8.11 Secret scan + image scan
- [x] 8.12 Eval gate on PRs
- [x] 8.13 Build and push images

### Wrap-up (README, demo, results)
- [x] 8.14 README: setup, run, architecture, results
- [x] 8.15 Demo script (3–4 golden cases end to end)
- [x] 8.16 Final eval results vs success criteria
- [x] 8.17 Update PROGRESS.md

---

## Stretch

### Stretch goals
- [x] S.1 Real Entra ID app registration + MSAL login
  > note: AUTH_MODE=entra (tenant JWKS, app roles, ABAC from the users table) + MSAL sign-in in the UI; guide docs/19; tested with a simulated tenant
- [x] S.2 Deploy to Azure Container Apps
  > note: ready-to-run kit (infra/deploy.sh / deploy.ps1, manual GitHub workflow); not deployed, by choice (docs/18)
- [x] S.3 Bicep/Terraform IaC for Key Vault, VNet, private endpoints
  > note: Bicep in infra/ (VNet, private endpoints + DNS, Key Vault, ACR, Files, managed identity); compiles with Bicep 0.50
- [x] S.4 Neo4j graph store
  > note: GRAPH_BACKEND=neo4j + `fincrime neo4j-load`; identical graphs to SQL on 179 full-dataset subjects; compose profile neo4j
- [x] S.5 Map report to a jurisdiction SAR/STR format
  > note: UK NCA SAR Portal fields + UKFIU glossary codes + DAML (`fincrime report --format nca`, `?format=nca-json|nca-md`)
- [x] S.6 Architecture diagrams in PowerPoint
  > note: final deck docs/FinCrime_AI_final_deck.pptx (21 slides, business case to results), built by tools/deck/build_deck.js

---

## Where it is (repo: github.com/jibrinsadiq/FinCrime_ai)
The summary ends with this file map. Add a row whenever a new important file or folder is created.

| Path | Description |
|---|---|
| README.md | project index |
| PROGRESS.md · CHECKLIST.md | tracking |
| docs/00_solution_overview.md | architecture, agent flow, stack |
| docs/01–10_*.md | design docs |
| docs/11_open_decisions.md | decisions log |
| docs/12_data_schema.md | Day 2 data spec |
| tools/ | status summary generator (script + Excel) |
| src/fincrime/ | application code (data, auth, audit, API) |
| tests/ | pytest suite |
| data/golden/ | golden cases (small, full) |
| pyproject.toml · uv.lock | dependencies (uv) |
| src/fincrime/agents/ · tools/ · services/ | Day 3 agents, tool registry, rules/screening/graph |
| prompts/ | versioned agent prompts |
| src/fincrime/orchestrator/ | Day 4 Supervisor graph, checkpoints, run/resume |
| src/fincrime/knowledge/ | Day 5 hybrid RAG: index, hybrid search, rerank, ACL, GraphRAG, eval |
| data/golden/retrieval_eval.jsonl | Day 5 retrieval eval set (66 questions) |
| src/fincrime/risk/ | Day 6 XGBoost risk model: features, training, SHAP, golden-case eval, model card |
| src/fincrime/reports/ | Day 6 SAR-style report builder, Markdown and PDF rendering |
| docs/13_model_card.md · docs/img/ | Day 6 model card (generated by `fincrime train-risk` on the full dataset) |
| src/fincrime/guardrails/ | Day 7 PII redaction, prompt-injection detector, tipping-off and data-leak checks |
| src/fincrime/evaluation/ | Day 7 eval harness (`fincrime eval`), red-team suite, access matrix |
| src/fincrime/orchestrator/approval.py | Day 7 decision rules: role checks, four-eyes, more_info |
| docs/14_system_card.md | Day 7 system card for the agentic system |
| src/fincrime/ui/ | Day 8 Streamlit analyst UI (`fincrime ui`) |
| src/fincrime/api/workbench.py | Day 8 UI endpoints: dev login, queue, graph, audit, feedback, metrics |
| src/fincrime/observability.py | Day 8 Langfuse / OpenTelemetry tracing |
| Dockerfile · docker-compose.yml | Day 8 images (api, ui) and local stack (+ Langfuse profile) |
| .github/workflows/ci.yml | Day 8 CI/CD: lint, types, tests, secret scan, eval gate, image scan and push |
| docs/16_demo_script.md · docs/17_final_results.md | Day 8 demo script and results vs success criteria |
| src/fincrime/reports/nca.py | Stretch S.5 UK NCA SAR mapping (glossary codes, DAML) |
| docs/FinCrime_AI_final_deck.pptx · tools/deck/ | Stretch S.6 final PowerPoint deck and its generator |
| infra/ · .github/workflows/deploy-azure.yml · docs/18_azure_deployment.md | Stretch S.2/S.3 Azure kit: Bicep, deploy scripts, manual deploy workflow, guide |
| src/fincrime/ui/entra.py · docs/19_entra_id_setup.md | Stretch S.1 Entra ID sign-in (MSAL) and setup guide |
| src/fincrime/services/graph_store.py | Stretch S.4 Neo4j graph store (load + read) |
