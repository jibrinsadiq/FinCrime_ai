// FinCrime AI on Azure (stretch goals S.2 + S.3). Deploys into one resource group:
//   network   VNet, app subnet, private-endpoint subnet, private DNS zones
//   platform  managed identity, Key Vault (private), Container Registry, Azure Files (private), Log Analytics
//   apps      Container Apps environment in the VNet: API (internal), UI (public), seed job
//
// Ready to use, not deployed by the project. See docs/18_azure_deployment.md, infra/deploy.sh / deploy.ps1
// and .github/workflows/deploy-azure.yml.

targetScope = 'resourceGroup'

@description('Short name used in every resource name (lowercase letters and digits, 3-10 characters).')
@minLength(3)
@maxLength(10)
param prefix string = 'fincrime'

param location string = resourceGroup().location

@description('Image tag pushed to the registry by the deploy script.')
param imageTag string = 'latest'

@description('mock = no LLM calls (demo, no key needed); live = OpenAI with openAiApiKey.')
@allowed(['mock', 'live'])
param appMode string = 'mock'

@allowed(['small', 'full'])
param dataSize string = 'small'

@description('OpenAI API key, stored in Key Vault. Leave empty for appMode=mock.')
@secure()
param openAiApiKey string = ''

@description('local = mock Entra user picker (demo only: anyone who reaches the UI can act as any user, so set uiAllowedCidrs); entra = real Microsoft Entra ID (docs/19).')
@allowed(['local', 'entra'])
param authMode string = 'local'

@description('Entra tenant id (GUID), for authMode=entra.')
param entraTenantId string = ''

@description('API app registration: Application ID URI, e.g. api://<client id>.')
param entraApiAudience string = ''

@description('API app registration: client id.')
param entraApiClientId string = ''

@description('UI app registration: client id.')
param entraUiClientId string = ''

@description('UI app registration: client secret, stored in Key Vault.')
@secure()
param entraUiClientSecret string = ''

@description('Public IP ranges allowed to reach the UI, e.g. ["203.0.113.10/32"]. Empty = open to the internet.')
param uiAllowedCidrs array = []

@description('true = Premium registry reachable only through a private endpoint (push images from inside the VNet).')
param privateRegistry bool = false

@description('false = network and platform only (first pass: the registry must exist before images are pushed).')
param deployApps bool = true

param tags object = {
  project: 'fincrime-ai'
  data: 'synthetic'
}

module network 'modules/network.bicep' = {
  name: 'network'
  params: { location: location, prefix: prefix, tags: tags }
}

module platform 'modules/platform.bicep' = {
  name: 'platform'
  params: {
    location: location
    prefix: prefix
    tags: tags
    endpointSubnetId: network.outputs.endpointSubnetId
    vaultZoneId: network.outputs.vaultZoneId
    fileZoneId: network.outputs.fileZoneId
    acrZoneId: network.outputs.acrZoneId
    privateRegistry: privateRegistry
    openAiApiKey: openAiApiKey
    uiClientSecret: entraUiClientSecret
  }
}

module apps 'modules/apps.bicep' = if (deployApps) {
  name: 'apps'
  params: {
    location: location
    prefix: prefix
    tags: tags
    appsSubnetId: network.outputs.appsSubnetId
    identityId: platform.outputs.identityId
    identityClientId: platform.outputs.identityClientId
    registryServer: platform.outputs.registryServer
    imageTag: imageTag
    vaultUri: platform.outputs.vaultUri
    storageName: platform.outputs.storageName
    shareName: platform.outputs.shareName
    logsName: platform.outputs.logsName
    hasOpenAiKey: platform.outputs.hasOpenAiKey
    hasUiSecret: platform.outputs.hasUiSecret
    appMode: appMode
    dataSize: dataSize
    authMode: authMode
    entraTenantId: entraTenantId
    entraApiAudience: entraApiAudience
    entraApiClientId: entraApiClientId
    entraUiClientId: entraUiClientId
    uiAllowedCidrs: uiAllowedCidrs
  }
}

output uiUrl string = deployApps ? apps!.outputs.uiUrl : ''
output seedJobName string = deployApps ? apps!.outputs.seedJobName : ''
output registryName string = platform.outputs.registryName
output keyVaultUri string = platform.outputs.vaultUri
