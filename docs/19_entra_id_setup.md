# 19. Microsoft Entra ID sign-in (stretch S.1)

**Status:** built and tested with a simulated tenant (signed test tokens and a fake MSAL client,
`tests/test_entra.py`); not yet run against a real tenant. Any Entra tenant works, including a free one.

## 1. How it works
| Piece | Local mode (`AUTH_MODE=local`, default) | Entra mode (`AUTH_MODE=entra`) |
|---|---|---|
| Sign-in | Mock user picker; the API signs an Entra-shaped token | "Sign in with Microsoft" (MSAL auth-code flow with PKCE, `src/fincrime/ui/entra.py`) |
| Token check | Local RS256 key | Tenant JWKS: signature, issuer, audience, tenant, expiry, v2.0 (`validate_entra_token`) |
| Roles | From the mock users table | Entra **app roles** in the token (`analyst_l1`, `analyst_l2`, `mlro`, `auditor`, `admin`); unknown roles are dropped |
| ABAC attributes (region, business unit, PII access, PEP clearance) | Mock users table | Users table, matched on the Entra object id, then the e-mail (`fincrime entra-user`). Not listed = sees nothing |
| Dev login endpoint | On (`AUTH_DEV_LOGIN`) | Always off |

Why attributes stay in our table: Entra tokens carry roles but not entitlements such as region or PEP
clearance. In a bank they would come from an entitlement system or directory extension attributes; the
users table plays that role here and every change to it is a deliberate admin step.

## 2. Register the apps (Entra admin centre, ~15 minutes)
**A. API app** (`FinCrime API`)
1. App registrations → New registration → name `FinCrime API`, single tenant, no redirect URI.
2. Expose an API → set Application ID URI (accept `api://<client id>`) → add scopes `Cases.Read` and
   `Cases.Create` (admins and users can consent).
3. App roles → create five roles, allowed member types *Users/Groups*, values exactly:
   `analyst_l1`, `analyst_l2`, `mlro`, `auditor`, `admin`.
4. Manifest → set `"requestedAccessTokenVersion": 2` (shown as `accessTokenAcceptedVersion` in older
   manifests) so tokens are v2.0.
5. Enterprise applications → FinCrime API → Users and groups → assign people (or groups) to roles.
   Optional: Properties → *Assignment required* = Yes, so unassigned users cannot get a token.

**B. UI app** (`FinCrime UI`)
1. New registration → `FinCrime UI`, single tenant, redirect URI platform **Web**:
   `http://localhost:8501` (local) and, after an Azure deploy, the UI URL the script prints.
2. Certificates & secrets → new client secret (copy the value now).
3. API permissions → Add → My APIs → FinCrime API → delegated `Cases.Read`, `Cases.Create` → Grant admin
   consent.

## 3. Run locally with Entra
Add to `.env` (the values are not secret except the client secret; keep `.env` out of git as usual):
```
AUTH_MODE=entra
AUTH_TENANT_ID=<tenant GUID>
AUTH_AUDIENCE=api://<API client id>
ENTRA_API_CLIENT_ID=<API client id>
ENTRA_UI_CLIENT_ID=<UI client id>
ENTRA_UI_CLIENT_SECRET=<UI client secret>
ENTRA_UI_REDIRECT_URI=http://localhost:8501
```
Give each person their attributes (their object id is on their user page in Entra):
```
uv run fincrime entra-user --oid <object id> --email jane@contoso.com --name "Jane Doe" --region all --business-unit all --pii
```
Then `uv run fincrime serve` and `uv run fincrime ui`, open http://localhost:8501 and choose
**Sign in with Microsoft**. The sidebar shows the roles and attributes the API applied.

## 4. On Azure
Set `AUTH_MODE=entra` and the same values as environment variables before `infra/deploy.ps1` (or as
repository variables and secrets for the workflow, docs/18 §4). The UI client secret goes to Key Vault.
After the first deploy add the printed UI URL as a Web redirect URI on the UI app; the redirect URI the
container uses is set by the template. Run `fincrime entra-user` for each person with
`az containerapp exec -n fincrime-api -g <rg> --command "fincrime entra-user ..."`.

## 5. Troubleshooting
| Symptom | Likely cause |
|---|---|
| `invalid token: Invalid audience` | `AUTH_AUDIENCE` is not the API's Application ID URI, or the UI asked for another API's scope |
| `invalid token: Invalid issuer` / `expected a v2.0 access token` | Manifest still issues v1 tokens: set `requestedAccessTokenVersion` to 2 |
| Signed in but sees no cases | No row in the users table for that person (`fincrime entra-user`), or region/business unit do not match |
| Roles empty | User not assigned an app role on the FinCrime API enterprise application |
| AADSTS50011 redirect mismatch | Add the exact UI URL (scheme, host, no trailing slash) as a Web redirect URI |
| Sign-in expired | The sign-in took over 10 minutes, or the UI restarted in between; start again |
