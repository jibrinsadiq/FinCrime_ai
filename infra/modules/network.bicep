// Virtual network (stretch S.3): one subnet for the Container Apps environment, one for private
// endpoints, and the private DNS zones that make the endpoints resolve inside the network.

param location string
param prefix string
param tags object
param addressPrefix string = '10.40.0.0/16'

var zones = [
  'privatelink.vaultcore.azure.net' // Key Vault
  'privatelink.file.${environment().suffixes.storage}' // Azure Files
  'privatelink.azurecr.io' // Container Registry (used when the registry is private)
]

resource vnet 'Microsoft.Network/virtualNetworks@2024-05-01' = {
  name: '${prefix}-vnet'
  location: location
  tags: tags
  properties: {
    addressSpace: { addressPrefixes: [addressPrefix] }
    subnets: [
      {
        name: 'apps'
        properties: {
          addressPrefix: cidrSubnet(addressPrefix, 23, 0) // 10.40.0.0/23
          delegations: [
            { name: 'aca', properties: { serviceName: 'Microsoft.App/environments' } }
          ]
        }
      }
      {
        name: 'private-endpoints'
        properties: {
          addressPrefix: cidrSubnet(addressPrefix, 24, 2) // 10.40.2.0/24
          privateEndpointNetworkPolicies: 'Enabled'
        }
      }
    ]
  }
}

resource dns 'Microsoft.Network/privateDnsZones@2024-06-01' = [
  for z in zones: {
    name: z
    location: 'global'
    tags: tags
  }
]

resource links 'Microsoft.Network/privateDnsZones/virtualNetworkLinks@2024-06-01' = [
  for (z, i) in zones: {
    parent: dns[i]
    name: '${prefix}-link'
    location: 'global'
    properties: {
      virtualNetwork: { id: vnet.id }
      registrationEnabled: false
    }
  }
]

output appsSubnetId string = vnet.properties.subnets[0].id
output endpointSubnetId string = vnet.properties.subnets[1].id
output vaultZoneId string = dns[0].id
output fileZoneId string = dns[1].id
output acrZoneId string = dns[2].id
