// Shared platform (stretch S.3): managed identity, Key Vault, Container Registry, storage for the
// app's data volume, Log Analytics. Key Vault and storage are reachable only through private
// endpoints. The registry stays public by default so `az acr build` can push; set
// privateRegistry=true (Premium SKU + private endpoint) once images are pushed from inside the network.

param location string
param prefix string
param tags object
param endpointSubnetId string
param vaultZoneId string
param fileZoneId string
param acrZoneId string
param privateRegistry bool
@secure()
param openAiApiKey string
@secure()
param uiClientSecret string

var suffix = uniqueString(resourceGroup().id)
// Built-in Azure role definition ids (public, the same in every tenant; not secrets).
var roles = {
  acrPull: '7f951dda-4ed3-4680-a7ca-43fe172d538d' // gitleaks:allow
  keyVaultSecretsUser: '4633458b-17de-408a-b874-0445c86b69e6' // gitleaks:allow
}

resource identity 'Microsoft.ManagedIdentity/userAssignedIdentities@2023-01-31' = {
  name: '${prefix}-id'
  location: location
  tags: tags
}

resource logs 'Microsoft.OperationalInsights/workspaces@2023-09-01' = {
  name: '${prefix}-logs'
  location: location
  tags: tags
  properties: {
    sku: { name: 'PerGB2018' }
    retentionInDays: 30
  }
}

// ------------------------------------------------------------------ Key Vault (secrets)
resource vault 'Microsoft.KeyVault/vaults@2023-07-01' = {
  name: take('${prefix}kv${suffix}', 24)
  location: location
  tags: tags
  properties: {
    tenantId: subscription().tenantId
    sku: { family: 'A', name: 'standard' }
    enableRbacAuthorization: true
    enableSoftDelete: true
    softDeleteRetentionInDays: 7
    enablePurgeProtection: true
    publicNetworkAccess: 'Disabled' // data plane only through the private endpoint
    networkAcls: { defaultAction: 'Deny', bypass: 'AzureServices' }
  }
}

// Secrets are written through Azure Resource Manager (control plane), so this works with public access off.
resource openAiSecret 'Microsoft.KeyVault/vaults/secrets@2023-07-01' = if (!empty(openAiApiKey)) {
  parent: vault
  name: 'openai-api-key'
  properties: { value: openAiApiKey }
}

resource uiSecret 'Microsoft.KeyVault/vaults/secrets@2023-07-01' = if (!empty(uiClientSecret)) {
  parent: vault
  name: 'ui-client-secret'
  properties: { value: uiClientSecret }
}

resource vaultRole 'Microsoft.Authorization/roleAssignments@2022-04-01' = {
  scope: vault
  name: guid(vault.id, identity.id, roles.keyVaultSecretsUser)
  properties: {
    principalId: identity.properties.principalId
    principalType: 'ServicePrincipal'
    roleDefinitionId: subscriptionResourceId('Microsoft.Authorization/roleDefinitions', roles.keyVaultSecretsUser)
  }
}

module vaultPe 'privateEndpoint.bicep' = {
  name: 'pe-vault'
  params: {
    location: location
    tags: tags
    name: '${prefix}-kv-pe'
    subnetId: endpointSubnetId
    targetId: vault.id
    groupId: 'vault'
    dnsZoneId: vaultZoneId
  }
}

// ------------------------------------------------------------------ Container Registry (images)
resource registry 'Microsoft.ContainerRegistry/registries@2023-07-01' = {
  name: take('${prefix}acr${suffix}', 50)
  location: location
  tags: tags
  sku: { name: privateRegistry ? 'Premium' : 'Basic' }
  properties: {
    adminUserEnabled: false // pulls use the managed identity
    publicNetworkAccess: privateRegistry ? 'Disabled' : 'Enabled'
  }
}

resource acrRole 'Microsoft.Authorization/roleAssignments@2022-04-01' = {
  scope: registry
  name: guid(registry.id, identity.id, roles.acrPull)
  properties: {
    principalId: identity.properties.principalId
    principalType: 'ServicePrincipal'
    roleDefinitionId: subscriptionResourceId('Microsoft.Authorization/roleDefinitions', roles.acrPull)
  }
}

module acrPe 'privateEndpoint.bicep' = if (privateRegistry) {
  name: 'pe-acr'
  params: {
    location: location
    tags: tags
    name: '${prefix}-acr-pe'
    subnetId: endpointSubnetId
    targetId: registry.id
    groupId: 'registry'
    dnsZoneId: acrZoneId
  }
}

// ------------------------------------------------------------------ Storage (data volume)
// SQLite database, risk model, Qdrant index, checkpoints and signing keys live on this file share,
// like the fincrime_data volume in docker-compose. SQLite on SMB needs a single API replica.
resource storage 'Microsoft.Storage/storageAccounts@2023-05-01' = {
  name: take('${prefix}st${suffix}', 24)
  location: location
  tags: tags
  sku: { name: 'Standard_LRS' }
  kind: 'StorageV2'
  properties: {
    minimumTlsVersion: 'TLS1_2'
    allowBlobPublicAccess: false
    supportsHttpsTrafficOnly: true
    publicNetworkAccess: 'Disabled'
    networkAcls: { defaultAction: 'Deny', bypass: 'AzureServices' }
  }
}

resource files 'Microsoft.Storage/storageAccounts/fileServices@2023-05-01' = {
  parent: storage
  name: 'default'
}

resource share 'Microsoft.Storage/storageAccounts/fileServices/shares@2023-05-01' = {
  parent: files
  name: 'fincrime-data'
  properties: { shareQuota: 20 } // GiB; the full dataset with model and index needs well under 2
}

module filePe 'privateEndpoint.bicep' = {
  name: 'pe-file'
  params: {
    location: location
    tags: tags
    name: '${prefix}-file-pe'
    subnetId: endpointSubnetId
    targetId: storage.id
    groupId: 'file'
    dnsZoneId: fileZoneId
  }
}

output identityId string = identity.id
output identityClientId string = identity.properties.clientId
output vaultUri string = vault.properties.vaultUri
output registryName string = registry.name
output registryServer string = registry.properties.loginServer
output storageName string = storage.name
output shareName string = share.name
output logsCustomerId string = logs.properties.customerId
output logsName string = logs.name
output hasOpenAiKey bool = !empty(openAiApiKey)
output hasUiSecret bool = !empty(uiClientSecret)
