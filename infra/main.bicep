// AI Code Reviewer: the same Azure resources as scripts/deploy-azure.sh (Phase 6).
//
// Creates only:
//   - a Storage Account with blob containers for code, reports, the review cache
//     and incoming uploads (used by the Phase 7 blob trigger)
//   - a Linux Consumption plan (Y1, pay-per-execution, has a monthly free grant)
//   - a Python Function App with the LLM settings
// No Azure OpenAI: the LLM is the Gemini free tier via its OpenAI-compatible API.
//
// Deploy (see infra/README.md):
//   az deployment group create -g <resource-group> -f infra/main.bicep -p infra/main.bicepparam

targetScope = 'resourceGroup'

@description('Azure region. Defaults to the resource group location.')
param location string = resourceGroup().location

@description('Short prefix for resource names (lowercase letters, digits and dashes).')
@minLength(3)
@maxLength(11)
param namePrefix string = 'aireview'

@description('Python version of the Function App. Linux Consumption supports up to 3.12.')
@allowed([
  '3.11'
  '3.12'
])
param pythonVersion string = '3.12'

@description('API key for the OpenAI-compatible LLM endpoint (Gemini free tier).')
@secure()
param llmApiKey string

@description('OpenAI-compatible base URL of the LLM provider.')
param llmBaseUrl string = 'https://generativelanguage.googleapis.com/v1beta/openai/'

@description('Model name. gemini-flash-lite-latest is the most reliable on the free tier.')
param llmModel string = 'gemini-flash-lite-latest'

@description('Blob containers to create.')
param containerNames array = [
  'code-files'
  'review-reports'
  'review-cache'
  'incoming-code'
]

@description('Tags added to every resource.')
param tags object = {
  project: 'ai-code-reviewer'
}

// Globally unique, deterministic names (same resource group -> same names on redeploy).
var suffix = uniqueString(resourceGroup().id)
var storageAccountName = take('${replace(toLower(namePrefix), '-', '')}${suffix}', 24)
var planName = '${namePrefix}-plan-${suffix}'
var functionAppName = '${namePrefix}-func-${suffix}'

resource storage 'Microsoft.Storage/storageAccounts@2023-05-01' = {
  name: storageAccountName
  location: location
  tags: tags
  kind: 'StorageV2'
  sku: {
    name: 'Standard_LRS' // cheapest redundancy; fine for a demo project
  }
  properties: {
    accessTier: 'Hot'
    minimumTlsVersion: 'TLS1_2'
    supportsHttpsTrafficOnly: true
    allowBlobPublicAccess: false // reports and code are never public
  }
}

resource blobService 'Microsoft.Storage/storageAccounts/blobServices@2023-05-01' = {
  parent: storage
  name: 'default'
}

resource containers 'Microsoft.Storage/storageAccounts/blobServices/containers@2023-05-01' = [
  for name in containerNames: {
    parent: blobService
    name: name
    properties: {
      publicAccess: 'None'
    }
  }
]

resource plan 'Microsoft.Web/serverfarms@2023-12-01' = {
  name: planName
  location: location
  tags: tags
  kind: 'functionapp'
  sku: {
    name: 'Y1'
    tier: 'Dynamic'
  }
  properties: {
    reserved: true // true = Linux
  }
}

var storageConnectionString = 'DefaultEndpointsProtocol=https;AccountName=${storage.name};EndpointSuffix=${environment().suffixes.storage};AccountKey=${storage.listKeys().keys[0].value}'

resource functionApp 'Microsoft.Web/sites@2023-12-01' = {
  name: functionAppName
  location: location
  tags: tags
  kind: 'functionapp,linux'
  properties: {
    serverFarmId: plan.id
    httpsOnly: true
    siteConfig: {
      linuxFxVersion: 'Python|${pythonVersion}'
      ftpsState: 'Disabled'
      minTlsVersion: '1.2'
      appSettings: [
        { name: 'AzureWebJobsStorage', value: storageConnectionString }
        { name: 'FUNCTIONS_EXTENSION_VERSION', value: '~4' }
        { name: 'FUNCTIONS_WORKER_RUNTIME', value: 'python' }
        { name: 'AZURE_STORAGE_CONNECTION_STRING', value: storageConnectionString }
        { name: 'LLM_API_KEY', value: llmApiKey }
        { name: 'LLM_BASE_URL', value: llmBaseUrl }
        { name: 'LLM_MODEL', value: llmModel }
        { name: 'AUTH_LEVEL', value: 'function' } // API needs a key; /api/ui stays public
      ]
    }
  }
}

// Names and URL only: never output keys or connection strings.
output functionAppName string = functionApp.name
output functionAppUrl string = 'https://${functionApp.properties.defaultHostName}'
output storageAccountName string = storage.name
