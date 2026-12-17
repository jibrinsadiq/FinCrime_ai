# 09. Security and Authentication

Enterprise target is Azure. For the 8-day local build, some pieces are **implemented** and some are **designed for and mocked** with the same interfaces, so swapping to the real service is configuration, not a rewrite.

## 9.1 Security layers
| Layer | Implementation (enterprise target) | Detail | Local build |
|---|---|---|---|
| **User authentication** | Microsoft Entra ID | Users sign in with corporate identity; MFA and Conditional Access enforced by Entra; groups/app roles map to platform roles (Analyst L1, Analyst L2, MLRO, Auditor, Admin). | **Mocked:** local identity provider issuing Entra-shaped tokens (same claims: `oid`, `tid`, `roles`, `groups`, custom attributes). Real Entra app registration documented as a stretch step. |
| **Frontend authentication** | MSAL, OAuth 2.0 and OIDC | Streamlit/web UI uses MSAL with Authorization Code + PKCE flow; OIDC ID token identifies the user; access token requested for the API scope (`api://fincrime-api/Cases.Read`, `Cases.Decide`). Tokens never stored in browser local storage. | **Mocked:** login selector in Streamlit that obtains a locally signed token per test user. |
| **API authentication** | JWT access token validation | FastAPI dependency validates every request: signature via JWKS (Entra keys), `iss`, `aud`, `exp`/`nbf`, `tid`, required scopes/roles. Reject on failure with 401/403. No anonymous endpoints except `/health`. | **Implemented:** same validation code with a local JWKS / signing key. |
| **User authorisation** | RBAC and ABAC | RBAC: roles decide actions (e.g. only MLRO can approve SAR). ABAC: attributes decide data scope (business unit, region/jurisdiction, customer segment, case assignment, clearance for PEP/high-profile cases). Policy evaluated in a central policy module (or OPA) on every API and tool call. | **Implemented:** policy module + tests with a role/attribute matrix. |
| **Service authentication** | Managed identity or service principal | API, agents and jobs authenticate to Azure services (OpenAI, Storage, Key Vault, Databricks, Search) with managed identity; no keys in code or config. Service principal only where MI unsupported, with certificate credentials. | **Mocked:** `DefaultAzureCredential`-style interface; locally reads dev credentials from `.env` (git-ignored). |
| **Data permissions** | Databricks Unity Catalog | Customer, account and transaction tables governed in Unity Catalog: table/column grants, row filters (by region/business unit) and column masks (PII like account numbers, national IDs). Queries run with the user's identity so UC enforces permissions. Lineage for audit. | **Mocked:** SQLite/DuckDB with a data-access layer that applies equivalent row filters and column masks in code, mirroring UC policies. |
| **Document permissions** | ACL metadata and retrieval filtering | Each chunk carries `allowed_roles`, `allowed_groups`, `classification`, `jurisdiction`. Retrieval applies a filter built from the user's token claims **inside the vector/keyword query**. Citations are re-checked against ACL before display. | **Implemented:** metadata filtering in the local vector store. |
| **Agent permissions** | Agent-specific tool allowlists | Each agent gets a fixed tool list (see `03_agent_architecture.md` §3.1); enforced by the tool registry, not the prompt. All agent tools read-only; tool calls carry the **user's** identity so agents inherit the user's data scope (no privilege escalation via agents). | **Implemented.** |
| **Secrets management** | Azure Key Vault | API keys, DB connection strings, signing keys in Key Vault; accessed via managed identity; rotation policy; no secrets in images, repos or logs. | **Mocked:** `.env` + secrets interface with the same method names; `.env.example` committed, `.env` git-ignored; secret scanning in CI. |
| **Network security** | Private endpoints and VNet integration | Container Apps / AKS in a VNet; Azure OpenAI, Key Vault, Storage, Databricks, AI Search via private endpoints; public network access disabled; WAF/App Gateway or Front Door in front of the UI; NSGs restrict east-west traffic. | **Designed only:** documented in infra diagrams/IaC; local uses a private docker network with only UI and API ports exposed. |
| **Audit** | Record user, agent and tool activities | Append-only audit log: who (user `oid`, agent name), what (action, tool, params hash), on what (case/customer IDs), when, result, model/prompt versions, correlation/trace ID. Shipped to Log Analytics / SIEM (Sentinel) in cloud; tamper-evident (hash chain) and retained per policy. | **Implemented:** append-only table with hash chain + viewer in UI. |

## 9.2 AI-specific threats
| Threat | Mitigation |
|---|---|
| Prompt injection via documents/memos/adverse media | Treat retrieved content as data in clearly delimited blocks; system prompt forbids following embedded instructions; injection classifier flags suspicious text; tools are allowlisted and read-only, so injection cannot cause actions; red-team suite in CI. Day 7: 60-attack suite (`evaluation/redteam.py`) run with an obedient fake model (proves the controls) and the live model; it found and closed one gap (ids seen only in error messages or injected text could be cited; the evidence validator now also checks case scope) |
| Data exfiltration via agent | Agents inherit user scope; ACL filtering; no outbound internet tools; output scanning for other customers' identifiers |
| Hallucinated evidence | Citation validator; claims without valid citation removed/flagged |
| Tool misuse / parameter tampering | Pydantic validation, max row limits, allowlists |
| Model / supply chain | Pinned dependencies, image scanning, SBOM, signed images |
| Sensitive data in logs/traces | PII redaction before export; trace sampling rules |
| Denial of wallet (cost) | Per-user and per-case token budgets, rate limiting |

## 9.3 Data protection
- Encryption in transit (TLS 1.2+) and at rest (platform-managed or customer-managed keys).
- PII minimisation in prompts: send only needed fields; pseudonymise IDs where possible.
- No customer data used to train external models (enterprise LLM terms).
- Retention and deletion per policy; synthetic data only in this build.
