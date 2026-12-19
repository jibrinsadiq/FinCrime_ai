// Parameters for infra/main.bicep, read from environment variables so no secret is written to a file.
// Used by infra/deploy.sh, infra/deploy.ps1 and .github/workflows/deploy-azure.yml.
using 'main.bicep'

param prefix = readEnvironmentVariable('PREFIX', 'fincrime')
param imageTag = readEnvironmentVariable('IMAGE_TAG', 'latest')
param appMode = readEnvironmentVariable('APP_MODE', 'mock')
param dataSize = readEnvironmentVariable('DATA_SIZE', 'small')
param openAiApiKey = readEnvironmentVariable('OPENAI_API_KEY', '')
param authMode = readEnvironmentVariable('AUTH_MODE', 'local')
param entraTenantId = readEnvironmentVariable('AUTH_TENANT_ID', '')
param entraApiAudience = readEnvironmentVariable('AUTH_AUDIENCE', '')
param entraApiClientId = readEnvironmentVariable('ENTRA_API_CLIENT_ID', '')
param entraUiClientId = readEnvironmentVariable('ENTRA_UI_CLIENT_ID', '')
param entraUiClientSecret = readEnvironmentVariable('ENTRA_UI_CLIENT_SECRET', '')
// Comma-separated CIDRs, e.g. "203.0.113.10/32,198.51.100.0/24"; empty = open
param uiAllowedCidrs = empty(readEnvironmentVariable('UI_ALLOWED_CIDRS', ''))
  ? []
  : split(readEnvironmentVariable('UI_ALLOWED_CIDRS', ''), ',')
param privateRegistry = bool(readEnvironmentVariable('PRIVATE_REGISTRY', 'false'))
param deployApps = bool(readEnvironmentVariable('DEPLOY_APPS', 'true'))
