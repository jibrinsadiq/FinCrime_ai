# Deploy FinCrime AI to Azure Container Apps (stretch S.2), PowerShell version of infra/deploy.sh.
# Needs: Azure CLI (az login done) and rights to create a resource group and role assignments.
#
#   $env:RESOURCE_GROUP="fincrime-rg"; $env:LOCATION="uksouth"; ./infra/deploy.ps1
#
# Settings are environment variables (see infra/main.bicepparam): APP_MODE, OPENAI_API_KEY, DATA_SIZE,
# AUTH_MODE (+ AUTH_TENANT_ID, AUTH_AUDIENCE, ENTRA_* for entra), UI_ALLOWED_CIDRS.
$ErrorActionPreference = "Stop"
Set-Location (Join-Path $PSScriptRoot "..")

$rg = if ($env:RESOURCE_GROUP) { $env:RESOURCE_GROUP } else { "fincrime-rg" }
$location = if ($env:LOCATION) { $env:LOCATION } else { "uksouth" }
if (-not $env:PREFIX) { $env:PREFIX = "fincrime" }
if (-not $env:IMAGE_TAG) { $env:IMAGE_TAG = (git rev-parse --short HEAD) }
function Check { if ($LASTEXITCODE -ne 0) { throw "command failed ($LASTEXITCODE)" } }

if ((-not $env:AUTH_MODE -or $env:AUTH_MODE -eq "local") -and -not $env:UI_ALLOWED_CIDRS) {
  Write-Warning "AUTH_MODE=local lets anyone who reaches the UI sign in as any mock user. Set UI_ALLOWED_CIDRS or use AUTH_MODE=entra (docs/19)."
}

Write-Host "==> Resource group $rg in $location"
az group create --name $rg --location $location --output none; Check

Write-Host "==> Network and platform (first pass)"
$env:DEPLOY_APPS = "false"
az deployment group create --resource-group $rg --name fincrime-platform --template-file infra/main.bicep --parameters infra/main.bicepparam --output none; Check
$acr = az deployment group show -g $rg -n fincrime-platform --query properties.outputs.registryName.value -o tsv; Check

Write-Host "==> Building images in $acr (tag $env:IMAGE_TAG)"
az acr build --registry $acr --image "fincrime-api:$env:IMAGE_TAG" --target api --file Dockerfile . --output none; Check
az acr build --registry $acr --image "fincrime-ui:$env:IMAGE_TAG" --target ui --file Dockerfile . --output none; Check

Write-Host "==> Container Apps"
$env:DEPLOY_APPS = "true"
az deployment group create --resource-group $rg --name fincrime-apps --template-file infra/main.bicep --parameters infra/main.bicepparam --output none; Check
$seed = az deployment group show -g $rg -n fincrime-apps --query properties.outputs.seedJobName.value -o tsv
$url = az deployment group show -g $rg -n fincrime-apps --query properties.outputs.uiUrl.value -o tsv

Write-Host "==> Seed job $seed (a few minutes)"
$exec = az containerapp job start -g $rg -n $seed --query name -o tsv; Check
for ($i = 0; $i -lt 120; $i++) {
  $status = az containerapp job execution show -g $rg -n $seed --job-execution-name $exec --query properties.status -o tsv
  if ($status -in @("Succeeded", "Failed")) { break }
  Start-Sleep -Seconds 15
}
Write-Host "    seed job: $status"
Write-Host "==> Done. UI: $url"
if ($env:AUTH_MODE -eq "entra") { Write-Host "    Add $url as a Web redirect URI on the UI app registration (docs/19)." }
