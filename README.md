# FinCrime AI

Enterprise multi-agent financial crime investigation platform: specialist AI agents gather and analyse evidence for AML alerts, an explainable XGBoost model scores risk, a hybrid RAG layer grounds findings in regulation and policy with citations, and a human analyst makes the final decision.

**Build plan:** 8 days. Tasks are ticked in [CHECKLIST.md](CHECKLIST.md); the daily summary lives in [PROGRESS.md](PROGRESS.md) and is generated with `python tools/status.py --write` (or the Excel version, `tools/status_template.xlsx`).

## Quick start (Windows, macOS or Linux)
Needs [uv](https://docs.astral.sh/uv/) (it installs Python 3.11+ for you).

```bash
uv sync                              # create .venv and install dependencies
copy .env.example .env               # Windows (use cp on macOS/Linux), then add your keys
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
docker compose up -d qdrant          # optional: Qdrant server; then set QDRANT_URL=http://localhost:6333
uv run pytest                        # tests
uv run ruff check src tests          # lint
```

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
  api/                 FastAPI app and schemas
  cli.py               `fincrime` command
tests/                 pytest suite
data/golden/           golden cases (committed); data/generated/ is git-ignored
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

## High-level architecture
```
 Analyst (Streamlit UI, MSAL login)
        │  JWT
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
 Observability: OpenTelemetry traces, metrics, cost; eval reports in CI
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
