// Parameters for main.bicep. The API key is read from the LLM_API_KEY environment
// variable when you deploy, so it is never written to a file or committed.
using './main.bicep'

param namePrefix = 'aireview'
param pythonVersion = '3.12'
param llmModel = 'gemini-flash-lite-latest'
param llmApiKey = readEnvironmentVariable('LLM_API_KEY')
