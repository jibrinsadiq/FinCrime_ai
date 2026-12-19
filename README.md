# FinCrime AI

Enterprise multi-agent financial crime investigation platform: specialist AI agents gather and analyse evidence for AML alerts, an explainable XGBoost model scores risk, a hybrid RAG layer grounds findings in regulation and policy with citations, and a human analyst makes the final decision.

**Status:** all 8 days built. Results against the success criteria: [docs/17_final_results.md](docs/17_final_results.md); demo: [docs/16_demo_script.md](docs/16_demo_script.md). Final presentation: [docs/FinCrime_AI_final_deck.pptx](docs/FinCrime_AI_final_deck.pptx). Stretch goals: UK SAR export (`fincrime report CASE-00001 --format nca`), Azure deploy kit ([docs/18](docs/18_azure_deployment.md)), Entra ID sign-in ([docs/19](docs/19_entra_id_setup.md)), Neo4j graph store (`fincrime neo4j-load`).

**Build plan:** 8 days. Tasks are ticked in [CHECKLIST.md](CHECKLIST.md); the daily summary lives in [PROGRESS.md](PROGRESS.md) and is generated with `python tools/status.py --write` (or the Excel version, `tools/status_template.xlsx`).

## Run it with Docker (one command)
Needs Docker Desktop. Put your settings in `.env` first (`copy .env.example .env`; `APP_MODE=live` and
`OPENAI_API_KEY` to run the agents, `DATA_SIZE=full` for the full dataset).

```bash
docker compose up -d --build        # seed job (data, risk model, index) -> API -> UI, plus Qdrant
                                    # UI: http://localhost:8501   API docs: http://localhost:8000/docs
docker compose --profile observability up -d   # optional: self-hosted Langfuse on http://localhost:3000
docker compose logs -f api          # follow the API
docker compose down                 # stop (add -v to wipe data, cases and the audit log)
```
Sign in by picking a mock user; each user sees only what their role, region, business unit and clearances
allow. Walk-through: [docs/16_demo_script.md](docs/16_demo_script.md).

## Quick start without Docker (Windows, macOS or Linux)
Needs [uv](https://docs.astral.sh/uv/) (it installs Python 3.11+ for you).

```bash
uv sync                              # create .venv and install dependencies (API, UI, dev tools)
copy .env.example .env               # Windows (use cp on macOS/Linux), then add your keys
uv run fincrime seed                 # Day 8: generate data, train the risk model, build the index (if missing)
uv run fincrime serve                # terminal 1: API on http://127.0.0.1:8000
uv run fincrime ui                   # terminal 2: Streamlit UI on http://127.0.0.1:8501
```

All commands:
```bash
uv run fincrime generate             # small synthetic dataset + golden cases (add --size full for ~137k txns)
uv run fincrime users                # mock users (roles, region, PII and PEP access)
uv run fincrime token USR-003        # access token for a user
uv run fincrime serve                # API on http://127.0.0.1:8000  (docs at /docs)
uv run fincrime run CASE-00011       # Day 4: Supervisor + agents, step by step (needs OPENAI_API_KEY)
uv run fincrime decide CASE-00011 approve --user USR-003 --reason "agree"   # Day 7: approve (role-checked)
uv run fincrime decide CASE-00011 approve --user USR-004 --reason "checked"  # SAR drafts: four-eyes MLRO check
uv run fincrime dead-letters         # cases that need manual investigation
uv run fincrime index                # Day 5: build the knowledge index (embedded Qdrant; OpenAI embeddings)
uv run fincrime search "tipping-off" --user USR-001   # hybrid search as a mock user (ACL applied)
uv run fincrime eval-retrieval       # Day 5: Precision/Recall@5, MRR, NDCG@5 + ACL leak check
uv run fincrime train-risk           # Day 6: train the XGBoost risk model (+ SHAP chart and model card)
uv run fincrime risk CASE-00011      # Day 6: case risk score with its top SHAP factors
uv run fincrime report CASE-00011    # Day 6: SAR-style report as Markdown + PDF (data/generated/<size>/reports/)
uv run fincrime eval                 # Day 7: eval harness, mock mode (free): retrieval, security, access matrix
uv run fincrime eval --mode live --publish   # Day 7: all golden cases live + judge + live red team (~$1)
uv run fincrime eval --mode live --failed --quick   # cheap re-check of the cases that missed last time
docker compose up -d qdrant          # optional: Qdrant server; then set QDRANT_URL=http://localhost:6333
uv run pytest                        # tests
uv run ruff check src tests          # lint
uv run python tools/mypy_ratchet.py  # type check (CI blocks new errors)
```

## CI/CD
GitHub Actions ([.github/workflows/ci.yml](.github/workflows/ci.yml)) on every push and pull request:
ruff, mypy ratchet, pytest (mock LLM), gitleaks secret scan, Docker build of both images with a Trivy
scan. Pull requests and a nightly run add the **eval gate** (`fincrime eval --mode mock` on the small
dataset: retrieval, ACL leaks, routing table, detection recall, red team, access matrix). Merges to
`main` push the images to GHCR. The live LLM eval stays a manual step on your PC because it costs money.

## Results
Live evaluation on the full dataset (103 golden cases): routing 1.0, citation accuracy 1.0, faithfulness
0.999, red team 60/60, 0 unauthorised accesses in 350 checks, risk-model pattern recall 1.0, about
$0.03-0.04 per case. Projected after the last fixes: correctness 0.937 and evidence coverage 0.903 (both
pass). Not met: case P95 latency (121.5 s against 60 s). Details and open items:
[docs/17_final_results.md](docs/17_final_results.md).

Call the API with the token, for example:
```bash
curl -H "Authorization: Bearer <token>" http://127.0.0.1:8000/alerts
curl -X POST -H "Authorization: Bearer <token>" "http://127.0.0.1:8000/cases/CASE-00011/run?stream=true"
curl -H "Authorization: Bearer <token>" "http://127.0.0.1:8000/cases/CASE-00011/report?format=pdf" -o report.pdf
curl -X POST -H "Authorization: Bearer <token>" -H "Idempotency-Key: 7f1c2b9e-0001" -H "Content-Type: application/json" \
     -d '{"decision": "approve", "reason": "pattern confirmed"}' http://127.0.0.1:8000/cases/CASE-00011/decision
```

## Code layout
```
src/fincrime/
  config.py            settings from .env (secrets as SecretStr)
  db/                  SQLAlchemy models and session
  data/                synthetic data generator, planted patterns, alert rules, documents, loader
  auth/                mock Entra tokens (RS256, JWKS) and RBAC/ABAC policy
  audit/               append-only hash-chained audit log
  knowledge/           Day 5 hybrid RAG: chunking, embeddings, Qdrant index, BM25, RRF, rerank, ACL, GraphRAG, eval
  risk/                Day 6 XGBoost risk model: features, training + tuning, SHAP, golden-case eval, model card
  reports/             Day 6 SAR-style report: builder, Markdown (Jinja2) and PDF (fpdf2) rendering
  guardrails/          Day 7 PII redaction, prompt-injection detection, tipping-off and data-leak checks
  evaluation/          Day 7 eval harness, red-team suite, unauthorised-access matrix
  orchestrator/        Day 4 Supervisor graph; Day 7 approval rules (approval.py), four-eyes, more_info
  api/                 FastAPI app and schemas; Day 8 UI endpoints (workbench.py)
  ui/                  Day 8 Streamlit analyst UI (app.py), API client, Plotly charts
  observability.py     Day 8 Langfuse / OpenTelemetry tracing (off without keys)
  cli.py               `fincrime` command
tests/                 pytest suite
data/golden/           golden cases (committed); data/generated/ is git-ignored
Dockerfile             api and ui images;  docker-compose.yml  local stack (+ Langfuse profile)
.github/workflows/     CI/CD
```

## Documentation
| # | Document | Covers |
|---|---|---|
| 00 | [Solution overview](docs/00_solution_overview.md) | Approved system architecture, agent flow and tech stack diagrams |
| 01 | [Business case](docs/01_business_case.md) | Problem, KPIs, ROI, success criteria, functional and non-functional requirements |
| 02 | [Solution paradigm](docs/02_solution_paradigm.md) | Where to use deterministic code vs agents vs humans |
| 03 | [Agent architecture](docs/03_agent_architecture.md) | 4 agents (max), autonomy levels, supervisor orchestration, failure handling (retries, idempotency, timeouts, fallbacks), framework, tool access |
| 04 | [Knowledge access (RAG)](docs/04_knowledge_rag.md) | Hybrid vector + GraphRAG, citations, ACL filtering |
| 05 | [Memory and state](docs/05_memory_state.md) | Shared `InvestigationCase` state, memory types, checkpointing |
| 06 | [LLM selection](docs/06_llm_selection.md) | Criteria, options, model tiering (open decision) |
| 07 | [Evaluation](docs/07_evaluation.md) | Evaluation layers, metrics, how each is measured, targets, CI gates |
| 08 | [Governance](docs/08_governance.md) | Human-in-the-loop, model risk, prompt management, guardrails, regulation |
| 09 | [Security](docs/09_security.md) | Entra ID, MSAL/OAuth/OIDC, JWT, RBAC/ABAC, managed identity, Unity Catalog, ACLs, allowlists, Key Vault, VNet, audit |
| 10 | [Deployment and observability](docs/10_deployment_observability.md) | Docker, CI/CD, Azure infra, traces, metrics, dashboards |
| 11 | [Decisions log](docs/11_open_decisions.md) | Day 1 decisions, local tech stack, designed-for vs mocked components |
| 12 | [Data schema](docs/12_data_schema.md) | Tables, planted laundering patterns, golden dataset format |
| 13 | [Model card](docs/13_model_card.md) | XGBoost risk model: data, features, metrics, SHAP, fairness, limitations (generated) |
| 14 | [System card](docs/14_system_card.md) | The agentic system: agents, tools, autonomy, guardrails, eval results, failure modes |
| 15 | Eval report (`docs/15_eval_report.md`) | Latest published `fincrime eval` report (created by `--publish`) |
| 16 | [Demo script](docs/16_demo_script.md) | Four golden cases end to end in the UI |
| 17 | [Final results](docs/17_final_results.md) | Results against the success criteria, open items |
| 18 | [Azure deployment kit](docs/18_azure_deployment.md) | Bicep, deploy scripts and workflow (stretch S.2, S.3) |
| 19 | [Entra ID setup](docs/19_entra_id_setup.md) | App registrations and real sign-in (stretch S.1) |

## High-level architecture
```
 Analyst (Streamlit UI; mock Entra user picker locally, MSAL in the cloud design)
        │  JWT (the UI only calls the API)
        ▼
 FastAPI ── auth (JWT, RBAC/ABAC) ── audit log
        │
        ▼
 LangGraph workflow
   preprocess (rules, screening, graph metrics, XGBoost+SHAP)  ← deterministic
   triage ──► 1. Supervisor agent
                ├─ 2. Transaction & Network Investigator ─┐ tools (allowlisted, read-only,
                └─ 3. KYC & Screening ────────────────────┘ user-scoped), run in parallel
              4. Compliance & Reporting ── Hybrid RAG (vector + GraphRAG, ACL-filtered)
                   ─► Validator ─► Human approval (interrupt) ─► Finalise
        │
        ▼
 Data: transactions / KYC / watchlists (Unity Catalog in cloud; SQLite/DuckDB locally)
 Observability: Langfuse/OpenTelemetry traces, Metrics page (cost, latency, overrides), eval gate in CI
```

## Day plan
1. Planning & architecture
2. Data (golden dataset with planted laundering patterns) & FastAPI
3. Specialist agents: Transaction & Network Investigator, KYC & Screening, Compliance & Reporting
4. Supervisor orchestration
5. Hybrid RAG (vector + GraphRAG)
6. XGBoost risk scoring (SHAP) + reports
7. Governance, evaluation, human approval
8. Streamlit, Docker, CI/CD, deploy (cloud deploy is stretch)
