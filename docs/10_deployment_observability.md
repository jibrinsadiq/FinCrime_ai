# 10. Deployment and Observability

## 10.1 Local stack (Day 8 target)
| Service | Tech | Notes |
|---|---|---|
| `api` | FastAPI + Uvicorn | Agents run inside the API process (LangGraph) or a worker |
| `ui` | Streamlit | Analyst UI |
| `db` | SQLite (file volume) | Source data, cases, audit, checkpoints |
| `vector` | Qdrant | RAG index with ACL payload filters |
| `langfuse` | Langfuse (self-hosted) + OpenTelemetry | LLM traces, cost, metrics |

One command: `docker compose up`. Seed data and indexes built by `make seed` / startup job.

## 10.2 Docker
- Multi-stage builds, slim Python base image, non-root user, pinned dependencies (`uv` or `pip-tools` lock file).
- Health checks for each service; config via environment variables; secrets never baked into images.
- Image scanning (Trivy) in CI.

## 10.3 CI/CD (GitHub Actions)
| Stage | Trigger | Steps |
|---|---|---|
| **CI** | Every push / PR | Lint (ruff), format check, type check (mypy), unit tests, integration tests with mock LLM, secret scan (gitleaks), dependency + image scan |
| **Eval gate** | PR to main (and nightly) | Run golden-set evaluation (`07_evaluation.md`); fail if gated metrics fall below thresholds; post report as artifact |
| **Build** | Merge to main | Build and tag images with git SHA; push to registry (GHCR locally, ACR in Azure) |
| **Deploy (stretch)** | Manual approval / tag | Deploy to staging, smoke tests, then production with approval |

## 10.4 Cloud infrastructure (stretch / designed for)
| Component | Azure service |
|---|---|
| Containers | Azure Container Apps (simpler) or AKS |
| Registry | Azure Container Registry |
| LLM | Azure OpenAI / Azure AI Foundry |
| Vector search | Azure AI Search (or pgvector on Azure Database for PostgreSQL) |
| Data | Azure Databricks + Unity Catalog, ADLS Gen2 |
| State/checkpoints | Azure Database for PostgreSQL |
| Secrets | Azure Key Vault |
| Identity | Entra ID, managed identities |
| Network | VNet, private endpoints, App Gateway/Front Door + WAF |
| Monitoring | Azure Monitor, Application Insights, Log Analytics, Sentinel |
| IaC | Bicep or Terraform, in `infra/`, deployed by pipeline |

Environments: `dev` → `staging` → `prod`, each with separate subscriptions/resource groups and identities.

## 10.5 Observability
| Signal | What | Tool |
|---|---|---|
| **Traces** | One trace per case: nodes, agent steps, tool calls, LLM calls (model, tokens, latency), retrieval results | OpenTelemetry → Jaeger/App Insights; LangSmith or Langfuse for LLM-specific view |
| **Metrics** | Latency P50/P95 per stage, throughput, error rate, retries, fallbacks, token usage, cost, eval scores, approval/override rates | Prometheus/Grafana locally; Azure Monitor in cloud |
| **Logs** | Structured JSON with correlation ID (= trace ID = case ID link); PII redacted | stdout → collector |
| **Audit** | Separate from app logs; append-only (see `09_security.md`) | DB table → SIEM |
| **Model monitoring** | Risk score distribution, feature drift (PSI), SHAP stability, retrieval hit rate | Scheduled job + dashboard |

### Alerts
- Error rate > 5% over 5 min; P95 latency over SLO; cost per case above budget; spike in prompt-injection flags; drift above threshold; eval score drop in nightly run.

### Dashboards
1. **Operations:** throughput, latency, errors, queue depth.
2. **AI quality:** faithfulness, citation accuracy, routing accuracy, completion rate.
3. **Cost:** tokens and $ per case, per model, per agent.
4. **Business:** handling time, time saved, approval/override rates, satisfaction.
