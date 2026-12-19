#!/usr/bin/env bash
# Deploy FinCrime AI to Azure Container Apps (stretch S.2). Needs: Azure CLI (az login done), rights to
# create a resource group and role assignments (Owner, or Contributor + User Access Administrator).
#
#   RESOURCE_GROUP=fincrime-rg LOCATION=uksouth ./infra/deploy.sh
#
# Settings are environment variables (see infra/main.bicepparam): APP_MODE=mock|live, OPENAI_API_KEY,
# DATA_SIZE, AUTH_MODE=local|entra (+ AUTH_TENANT_ID, AUTH_AUDIENCE, ENTRA_* for entra), UI_ALLOWED_CIDRS.
# Steps: resource group -> network + platform -> build images in the registry -> apps -> seed job.
set -euo pipefail
cd "$(dirname "$0")/.."

RESOURCE_GROUP="${RESOURCE_GROUP:-fincrime-rg}"
LOCATION="${LOCATION:-uksouth}"
export PREFIX="${PREFIX:-fincrime}"
export IMAGE_TAG="${IMAGE_TAG:-$(git rev-parse --short HEAD 2>/dev/null || date +%Y%m%d%H%M)}"

if [[ "${AUTH_MODE:-local}" == "local" && -z "${UI_ALLOWED_CIDRS:-}" ]]; then
  echo "WARNING: AUTH_MODE=local lets anyone who reaches the UI sign in as any mock user."
  echo "         Set UI_ALLOWED_CIDRS (e.g. your IP/32) or use AUTH_MODE=entra (docs/19)."
fi

echo "==> Resource group $RESOURCE_GROUP in $LOCATION"
az group create --name "$RESOURCE_GROUP" --location "$LOCATION" --output none

echo "==> Network and platform (first pass)"
DEPLOY_APPS=false az deployment group create --resource-group "$RESOURCE_GROUP" --name fincrime-platform \
  --template-file infra/main.bicep --parameters infra/main.bicepparam --output none
ACR="$(az deployment group show -g "$RESOURCE_GROUP" -n fincrime-platform --query properties.outputs.registryName.value -o tsv)"

echo "==> Building images in $ACR (tag $IMAGE_TAG)"
az acr build --registry "$ACR" --image "fincrime-api:$IMAGE_TAG" --target api --file Dockerfile . --output none
az acr build --registry "$ACR" --image "fincrime-ui:$IMAGE_TAG" --target ui --file Dockerfile . --output none

echo "==> Container Apps"
DEPLOY_APPS=true az deployment group create --resource-group "$RESOURCE_GROUP" --name fincrime-apps \
  --template-file infra/main.bicep --parameters infra/main.bicepparam --output none
OUT() { az deployment group show -g "$RESOURCE_GROUP" -n fincrime-apps --query "properties.outputs.$1.value" -o tsv; }
SEED="$(OUT seedJobName)"; URL="$(OUT uiUrl)"

echo "==> Seed job $SEED (generate data, train the risk model, build the index; a few minutes)"
EXEC="$(az containerapp job start -g "$RESOURCE_GROUP" -n "$SEED" --query name -o tsv)"
for _ in $(seq 1 120); do
  STATUS="$(az containerapp job execution show -g "$RESOURCE_GROUP" -n "$SEED" --job-execution-name "$EXEC" --query properties.status -o tsv)"
  [[ "$STATUS" == "Succeeded" || "$STATUS" == "Failed" ]] && break
  sleep 15
done
echo "    seed job: $STATUS"

echo "==> Done. UI: $URL"
[[ "${AUTH_MODE:-local}" == "entra" ]] && echo "    Add $URL as a Web redirect URI on the UI app registration (docs/19)."
exit 0
