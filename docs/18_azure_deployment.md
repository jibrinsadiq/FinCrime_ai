# 18. Azure deployment kit (stretch S.2 + S.3)

**Status:** ready to use, not deployed by the project. Everything below runs from a fresh Azure
subscription; nothing in it depends on the project owner's account. The templates compile with the
Bicep CLI (checked 2026-12-19, Bicep 0.50); no deployment has been run against Azure.

## 1. What gets deployed

```
                Internet ──(HTTPS, optional IP allow-list)──► UI  (Container App, public ingress)
                                                              │ http://<prefix>-api (inside the environment)
 ┌──────────────────────── Virtual network 10.40.0.0/16 ──────▼───────────────────────────────────┐
 │ subnet apps 10.40.0.0/23 (delegated)                                                          │
 │   Container Apps environment (workload profiles, Consumption)                                 │
 │     API  (internal ingress, 1 replica max, scales to zero)    seed job (manual)               │
 │       └── Azure Files volume /app/data/generated  (SQLite, model, Qdrant index, keys)         │
 │ subnet private-endpoints 10.40.2.0/24                                                        │
 │   Key Vault PE · Azure Files PE · (Container Registry PE when privateRegistry=true)           │
 │ private DNS zones: privatelink.vaultcore.azure.net · privatelink.file.core.windows.net ·      │
 │                   privatelink.azurecr.io                                                      │
 └──────────────────────────────────────────────────────────────────────────────────────────────┘
   User-assigned managed identity: AcrPull on the registry, Key Vault Secrets User on the vault
   Log Analytics: container logs
```

| File | What it holds |
|---|---|
| `infra/main.bicep` | Entry point: parameters, three modules, outputs (UI URL, seed job, registry, vault) |
| `infra/main.bicepparam` | Parameters read from environment variables, so no secret is written to a file |
| `infra/modules/network.bicep` | VNet, subnets, private DNS zones and links |
| `infra/modules/platform.bicep` | Managed identity, Key Vault (RBAC, purge protection, public access off), registry, storage + file share (public access off), Log Analytics, role assignments, private endpoints |
| `infra/modules/privateEndpoint.bicep` | One private endpoint + DNS zone group |
| `infra/modules/apps.bicep` | Container Apps environment in the VNet, API, UI, seed job, Key Vault secret references, volume |
| `infra/deploy.sh` · `infra/deploy.ps1` | One-command deploy (bash or PowerShell) |
| `.github/workflows/deploy-azure.yml` | Manual "Deploy to Azure" workflow with OIDC sign-in |

Security choices (docs/09): no secret in images, templates or files (Key Vault references read with the
managed identity); Key Vault and storage reachable only through private endpoints; the API has no public
ingress; registry pulls use the managed identity (admin user off); the UI can be limited to listed IPs.

## 2. Before you start
- An Azure subscription and the Azure CLI (`az login`).
- Rights to create a resource group **and role assignments** (Owner, or Contributor + User Access
  Administrator), because the template grants the managed identity AcrPull and Key Vault Secrets User.
- Register the providers once: `az provider register -n Microsoft.App` (and `Microsoft.ContainerRegistry`,
  `Microsoft.KeyVault`, `Microsoft.Network`, `Microsoft.OperationalInsights`, `Microsoft.Storage`).
- Choose the sign-in mode:
  - `AUTH_MODE=entra` (recommended for anything shared): set up the two app registrations first (docs/19).
  - `AUTH_MODE=local` (demo only): the mock user picker. Anyone who reaches the UI can act as any mock
    user, so also set `UI_ALLOWED_CIDRS` to your own IP (`curl ifconfig.me`, then `<ip>/32`).

## 3. Deploy from your PC

PowerShell (Windows):
```powershell
az login
$env:RESOURCE_GROUP = "fincrime-rg"; $env:LOCATION = "uksouth"
$env:APP_MODE = "mock"                # or "live" plus $env:OPENAI_API_KEY = "sk-..."
$env:AUTH_MODE = "local"; $env:UI_ALLOWED_CIDRS = "203.0.113.10/32"   # your IP
./infra/deploy.ps1
```
bash:
```bash
az login
RESOURCE_GROUP=fincrime-rg LOCATION=uksouth APP_MODE=mock AUTH_MODE=local UI_ALLOWED_CIDRS=203.0.113.10/32 \
  ./infra/deploy.sh
```
The script: creates the resource group → deploys network and platform → builds both images in the registry
(`az acr build`, no local Docker needed) → deploys the Container Apps → runs the seed job (synthetic data,
risk model, knowledge index; a few minutes) → prints the UI URL. Re-running it updates in place.

All settings: `PREFIX` (default `fincrime`), `IMAGE_TAG`, `APP_MODE`, `DATA_SIZE`, `OPENAI_API_KEY`,
`AUTH_MODE`, `AUTH_TENANT_ID`, `AUTH_AUDIENCE`, `ENTRA_API_CLIENT_ID`, `ENTRA_UI_CLIENT_ID`,
`ENTRA_UI_CLIENT_SECRET`, `UI_ALLOWED_CIDRS` (comma-separated), `PRIVATE_REGISTRY`.

## 4. Deploy from GitHub Actions
1. Create an app registration (or user-assigned identity) for the deployer and give it Owner (or
   Contributor + User Access Administrator) on the subscription or a pre-created resource group.
2. Add a federated credential: issuer `https://token.actions.githubusercontent.com`, subject
   `repo:<owner>/<repo>:environment:azure`, audience `api://AzureADTokenExchange`.
3. In the repository: create the environment `azure` (add yourself as a required reviewer), then secrets
   `AZURE_CLIENT_ID`, `AZURE_TENANT_ID`, `AZURE_SUBSCRIPTION_ID` (+ `OPENAI_API_KEY`,
   `ENTRA_UI_CLIENT_SECRET` if used) and variables `AUTH_TENANT_ID`, `AUTH_AUDIENCE`, `ENTRA_API_CLIENT_ID`,
   `ENTRA_UI_CLIENT_ID`, `UI_ALLOWED_CIDRS` as needed.
4. Actions → **Deploy to Azure** → Run workflow. No stored password: the job exchanges GitHub's OIDC token.

## 5. Cost (approximate, idle)
Both apps scale to zero, so idle cost is mostly fixed items. List prices change: check the
[Private Link](https://azure.microsoft.com/pricing/details/private-link/) and
[Container Registry](https://azure.microsoft.com/pricing/details/container-registry/) pages or the
Azure pricing calculator for your region.

| Item | Rough monthly cost |
|---|---|
| 2 private endpoints (Key Vault, Files), about $0.01/hour each | ~$15 |
| Container Registry Basic | ~$5 |
| Container Apps (consumption, scale to zero; monthly free grant covers light demo use) | $0-10 |
| Storage, Key Vault, Log Analytics (small volumes) | ~$2-5 |
| **Total for a mostly idle demo** | **~$25-35** |
| `privateRegistry=true` (Premium + a third endpoint) | add ~$50 |
| `APP_MODE=live` | plus OpenAI usage, about $0.03 per case run |

Delete everything with `az group delete -n fincrime-rg` (Key Vault stays soft-deleted for 7 days with
purge protection, so reuse a different `PREFIX` or wait before redeploying with the same name).

## 6. Limits and next steps
- **SQLite on Azure Files**: one API replica only (`maxReplicas: 1`, `nobrl` mount option). For more
  replicas, move to Azure Database for PostgreSQL (D6 cloud target) and a Qdrant server or Azure AI Search.
- **Cold start**: the API scales to zero; the first request after idle waits ~20 s. Set `minReplicas: 1`
  in `apps.bicep` to avoid it (costs more).
- **Registry access**: public by default so `az acr build` can push. For a fully private registry set
  `PRIVATE_REGISTRY=true` and push from a runner inside the VNet (ACR Tasks agent pool or self-hosted runner).
- **Edge**: for production put Front Door with WAF in front of the UI and make the environment internal.
- **Observability**: container logs go to Log Analytics; for LLM traces set the `LANGFUSE_*` variables to
  a Langfuse instance (cloud or self-hosted) as in docs/10.
