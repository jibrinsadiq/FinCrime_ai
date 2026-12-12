# 00. Solution Overview (approved Day 1, 2026-12-11)

Text diagrams for now; final diagrams will be drawn in PowerPoint after the project.

## 1. System solution architecture
```
┌──────────────────────────── PRESENTATION ────────────────────────────┐
│  Streamlit Analyst UI: case queue · case view · network graph ·       │
│  SHAP chart · cited SAR draft · Approve / Reject / More info           │
│  Login: mock Entra (MSAL/OIDC-shaped)                                  │
└───────────────────────────────┬──────────────────────────────────────┘
                                │ HTTPS + JWT bearer token
┌───────────────────────────────▼──────────────────────────────────────┐
│ API LAYER: FastAPI                                                     │
│ JWT validation → RBAC/ABAC policy → idempotency → audit log           │
│ /cases  /cases/{id}/run  /cases/{id}/decision  /customers  /health     │
└───────────────────────────────┬──────────────────────────────────────┘
                                │
┌───────────────────────────────▼──────────────────────────────────────┐
│ ORCHESTRATION LAYER: LangGraph (shared InvestigationCase state)        │
│  Supervisor ─► Investigator │ KYC & Screening ─► Compliance & Reporting│
│  checkpoints · retries · timeouts · budgets · human-approval interrupt │
└──────┬──────────────────┬───────────────────┬────────────────────────┘
       │ allowlisted,     │                   │
       │ read-only tools  │                   │
┌──────▼────────────┐ ┌───▼─────────────┐ ┌───▼───────────────────────┐
│ DETERMINISTIC     │ │ KNOWLEDGE (RAG) │ │ LLM GATEWAY               │
│ SERVICES          │ │ Qdrant vectors  │ │ LLMClient interface       │
│ rules engine      │ │ + BM25 hybrid   │ │ azure_openai | anthropic  │
│ sanctions/PEP     │ │ + reranker      │ │ | ollama | mock           │
│ NetworkX graph    │ │ GraphRAG        │ │ token/cost tracking       │
│ XGBoost + SHAP    │ │ ACL filtering   │ └───────────────────────────┘
│ validators, PII   │ └───────┬─────────┘
└──────┬────────────┘         │
┌──────▼──────────────────────▼────────────────────────────────────────┐
│ DATA LAYER: SQLite (customers, accounts, txns, KYC, watchlists,        │
│ alerts, cases, checkpoints, audit) · docs/ (policy, FATF, media)       │
│ Data-access layer applies row filters + PII masks (mirrors Unity Cat.) │
└──────────────────────────────────────────────────────────────────────┘
 CROSS-CUTTING: Langfuse + OpenTelemetry · audit hash-chain · .env secrets
 (Key Vault interface) · Docker Compose · GitHub Actions CI + eval gate
```

## 2. Agent flow architecture (4 agents)
```
 Alert / Case
     │
     ▼
 [preprocess]  deterministic: load data, typology rules, sanctions/PEP
     │         screening, graph metrics, XGBoost score + SHAP
     ▼
 [triage]  deterministic
     │
     ├── low risk & no hits ─────────────────────────────┐
     ▼                                                   │
 ┌─────────────────┐                                     │
 │ 1. SUPERVISOR   │  picks specialists, max 8 steps     │
 └──┬───────────┬──┘                                     │
    │ parallel  │                                        │
    ▼           ▼                                        │
 ┌──────────────────┐  ┌──────────────────┐              │
 │ 2. TRANSACTION & │  │ 3. KYC &         │              │
 │ NETWORK          │  │ SCREENING        │              │
 │ INVESTIGATOR     │  │ KYC profile,     │              │
 │ txns, typologies,│  │ sanctions/PEP,   │              │
 │ graph, GraphRAG  │  │ adverse media    │              │
 └────────┬─────────┘  └────────┬─────────┘              │
          └──── findings ───────┘                        │
                    ▼                                    │
          SUPERVISOR merges → enough evidence? ─ no ─► loops back (budgeted)
                    │ yes                                │
                    ▼                                    │
 ┌───────────────────────────────┐◄─────────────────────┘
 │ 4. COMPLIANCE & REPORTING     │  RAG: FATF, policy, past cases
 │ typology mapping + 5W+H SAR   │  every claim cited
 │ narrative + recommendation    │
 └──────────────┬────────────────┘
                ▼
 [validate]  deterministic: schema, citations, PII, matches risk score
                │ fail → 1 repair pass
                ▼
 [human approval]  LangGraph interrupt: Analyst/MLRO
                │  approve · reject · request more info
                ▼
 [finalise]  status update + audit record
```
Failure path: any agent error → retry with backoff → fallback model or deterministic route → still failing → "needs manual investigation" queue. Nothing is dropped silently.

## 3. Technology stack
| Layer | Local build | Enterprise target |
|---|---|---|
| UI | Streamlit | Same, behind Front Door/WAF |
| Auth | Mock Entra tokens + JWT validation (PyJWT) | Entra ID, MSAL |
| API | FastAPI, Pydantic v2 | Azure Container Apps |
| Orchestration | LangGraph | Same |
| LLM | `LLMClient` (azure_openai / anthropic / ollama / mock) | Azure OpenAI or AI Foundry |
| Vector DB | Qdrant | Azure AI Search |
| Graph | NetworkX | Neo4j (optional) |
| Risk model | XGBoost + SHAP | Same, tracked in MLflow |
| Database | SQLite + SQLAlchemy | Postgres + Databricks Unity Catalog |
| Secrets | `.env` behind a secrets interface | Azure Key Vault + managed identity |
| Observability | Langfuse + OpenTelemetry | App Insights / Azure Monitor |
| Quality | pytest, ruff, mypy, eval harness | Same in CI |
| Delivery | Docker Compose, GitHub Actions | ACR + Container Apps, Bicep/Terraform |

## 4. Planning outcome
- **Scope:** investigation assistant on synthetic data. The AI recommends; a human decides.
- **Decisions:** D1–D13 closed (see `11_open_decisions.md`); only the LLM provider awaits API-key confirmation.
- **Success criteria:** ≥ 90% planted patterns detected, ≥ 95% claims cited, routing ≥ 90%, 0 unauthorised access, P95 < 60 s.
