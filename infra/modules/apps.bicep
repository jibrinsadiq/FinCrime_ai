// Azure Container Apps (stretch S.2): a VNet-integrated environment with the API (internal ingress),
// the Streamlit UI (public ingress, optional IP allow-list) and the one-off seed job. Images come from
// the registry with the managed identity; secrets are Key Vault references; the data volume is the
// Azure Files share reached over its private endpoint.

param location string
param prefix string
param tags object
param appsSubnetId string
param identityId string
param identityClientId string
param registryServer string
param imageTag string
param vaultUri string
param storageName string
param shareName string
param logsName string
param hasOpenAiKey bool
param hasUiSecret bool
param appMode string
param dataSize string
param authMode string
param entraTenantId string
param entraApiAudience string
param entraApiClientId string
param entraUiClientId string
param uiAllowedCidrs array

var apiName = '${prefix}-api'
var uiName = '${prefix}-ui'
var volumeName = 'data'
var mountPath = '/app/data/generated'
var registries = [{ server: registryServer, identity: identityId }]

resource logs 'Microsoft.OperationalInsights/workspaces@2023-09-01' existing = {
  name: logsName
}

resource storage 'Microsoft.Storage/storageAccounts@2023-05-01' existing = {
  name: storageName
}

resource env 'Microsoft.App/managedEnvironments@2024-03-01' = {
  name: '${prefix}-env'
  location: location
  tags: tags
  properties: {
    vnetConfiguration: {
      infrastructureSubnetId: appsSubnetId
      internal: false // the UI is reachable from the internet (restrict it with uiAllowedCidrs)
    }
    workloadProfiles: [{ name: 'Consumption', workloadProfileType: 'Consumption' }]
    appLogsConfiguration: {
      destination: 'log-analytics'
      logAnalyticsConfiguration: {
        customerId: logs.properties.customerId
        sharedKey: logs.listKeys().primarySharedKey
      }
    }
  }
}

resource envStorage 'Microsoft.App/managedEnvironments/storages@2024-03-01' = {
  parent: env
  name: volumeName
  properties: {
    azureFile: {
      accountName: storage.name
      accountKey: storage.listKeys().keys[0].value
      shareName: shareName
      accessMode: 'ReadWrite'
    }
  }
}

// Settings shared by the API and the seed job (same names as in .env and docker-compose.yml).
var appEnv = concat(
  [
    { name: 'APP_MODE', value: appMode }
    { name: 'DATA_SIZE', value: dataSize }
    { name: 'AUTH_KEY_DIR', value: '${mountPath}/.keys' }
    { name: 'AUTH_MODE', value: authMode }
    { name: 'AUTH_DEV_LOGIN', value: authMode == 'local' ? 'true' : 'false' }
  ],
  authMode == 'entra'
    ? [
        { name: 'AUTH_TENANT_ID', value: entraTenantId }
        { name: 'AUTH_AUDIENCE', value: entraApiAudience }
        { name: 'ENTRA_API_CLIENT_ID', value: entraApiClientId }
      ]
    : [],
  hasOpenAiKey ? [{ name: 'OPENAI_API_KEY', secretRef: 'openai-api-key' }] : []
)
var appSecrets = hasOpenAiKey
  ? [{ name: 'openai-api-key', keyVaultUrl: '${vaultUri}secrets/openai-api-key', identity: identityId }]
  : []
// SQLite on SMB: nobrl turns off byte-range locks the share does not support; uid/gid = the image's app user.
var volumes = [
  {
    name: volumeName
    storageType: 'AzureFile'
    storageName: envStorage.name
    mountOptions: 'dir_mode=0770,file_mode=0660,uid=10001,gid=10001,mfsymlinks,nobrl'
  }
]
var mounts = [{ volumeName: volumeName, mountPath: mountPath }]

resource seed 'Microsoft.App/jobs@2024-03-01' = {
  name: '${prefix}-seed'
  location: location
  tags: tags
  identity: { type: 'UserAssigned', userAssignedIdentities: { '${identityId}': {} } }
  properties: {
    environmentId: env.id
    workloadProfileName: 'Consumption'
    configuration: {
      triggerType: 'Manual'
      replicaTimeout: 3600
      replicaRetryLimit: 0
      manualTriggerConfig: { parallelism: 1, replicaCompletionCount: 1 }
      registries: registries
      secrets: appSecrets
    }
    template: {
      containers: [
        {
          name: 'seed'
          image: '${registryServer}/fincrime-api:${imageTag}'
          command: ['fincrime', 'seed']
          env: appEnv
          resources: { cpu: json('2.0'), memory: '4Gi' }
          volumeMounts: mounts
        }
      ]
      volumes: volumes
    }
  }
}

resource api 'Microsoft.App/containerApps@2024-03-01' = {
  name: apiName
  location: location
  tags: tags
  identity: { type: 'UserAssigned', userAssignedIdentities: { '${identityId}': {} } }
  properties: {
    environmentId: env.id
    workloadProfileName: 'Consumption'
    configuration: {
      activeRevisionsMode: 'Single'
      ingress: {
        external: false // only the UI (inside the environment) calls the API
        targetPort: 8000
        transport: 'http'
        allowInsecure: true // plain HTTP inside the environment's network
      }
      registries: registries
      secrets: appSecrets
    }
    template: {
      containers: [
        {
          name: 'api'
          image: '${registryServer}/fincrime-api:${imageTag}'
          env: concat(appEnv, [{ name: 'AZURE_CLIENT_ID', value: identityClientId }])
          resources: { cpu: json('1.0'), memory: '2Gi' }
          volumeMounts: mounts
          probes: [
            { type: 'Liveness', httpGet: { path: '/health', port: 8000 }, periodSeconds: 30 }
            { type: 'Readiness', httpGet: { path: '/health', port: 8000 }, periodSeconds: 15 }
          ]
        }
      ]
      // SQLite + file share: exactly one writer. Scale to zero when idle (first request waits ~20 s).
      scale: { minReplicas: 0, maxReplicas: 1 }
      volumes: volumes
    }
  }
}

var uiEntraEnv = authMode == 'entra'
  ? [
      { name: 'AUTH_TENANT_ID', value: entraTenantId }
      { name: 'AUTH_AUDIENCE', value: entraApiAudience }
      { name: 'ENTRA_UI_CLIENT_ID', value: entraUiClientId }
      { name: 'ENTRA_UI_REDIRECT_URI', value: 'https://${uiName}.${env.properties.defaultDomain}' }
    ]
  : []

resource ui 'Microsoft.App/containerApps@2024-03-01' = {
  name: uiName
  location: location
  tags: tags
  identity: { type: 'UserAssigned', userAssignedIdentities: { '${identityId}': {} } }
  properties: {
    environmentId: env.id
    workloadProfileName: 'Consumption'
    configuration: {
      activeRevisionsMode: 'Single'
      ingress: {
        external: true
        targetPort: 8501
        transport: 'auto'
        stickySessions: { affinity: 'sticky' } // Streamlit keeps session state per replica
        ipSecurityRestrictions: [
          for (cidr, i) in uiAllowedCidrs: { name: 'allow-${i}', action: 'Allow', ipAddressRange: cidr }
        ]
      }
      registries: registries
      secrets: hasUiSecret
        ? [{ name: 'ui-client-secret', keyVaultUrl: '${vaultUri}secrets/ui-client-secret', identity: identityId }]
        : []
    }
    template: {
      containers: [
        {
          name: 'ui'
          image: '${registryServer}/fincrime-ui:${imageTag}'
          env: concat(
            [
              { name: 'API_URL', value: 'http://${apiName}' }
              { name: 'AUTH_MODE', value: authMode }
            ],
            uiEntraEnv,
            hasUiSecret ? [{ name: 'ENTRA_UI_CLIENT_SECRET', secretRef: 'ui-client-secret' }] : []
          )
          resources: { cpu: json('0.5'), memory: '1Gi' }
        }
      ]
      scale: { minReplicas: 0, maxReplicas: 2 }
    }
  }
  dependsOn: [api]
}

output uiUrl string = 'https://${ui.properties.configuration.ingress.fqdn}'
output seedJobName string = seed.name
output environmentDomain string = env.properties.defaultDomain
