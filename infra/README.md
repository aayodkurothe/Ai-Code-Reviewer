# Infrastructure as Code (Bicep)

`main.bicep` describes the Azure resources for the reviewer. It is the declarative
version of `scripts/deploy-azure.sh` (Phase 6); both create the same things:

| Resource | Details |
|---|---|
| Storage account | `Standard_LRS`, HTTPS + TLS 1.2 only, no public blob access |
| Blob containers | `code-files`, `review-reports`, `review-cache`, `incoming-code` |
| App Service plan | Linux **Consumption** (`Y1` / Dynamic): pay per execution, monthly free grant |
| Function App | Python 3.12, Functions v4, LLM + storage app settings |

No Azure OpenAI: the LLM is the Gemini free tier through its OpenAI-compatible API.

> **Status:** written and compiled in CI, **not deployed yet** (Azure access pending).
> Until Phase 6 switches the HTTP auth level to `FUNCTION`, the endpoints are
> anonymous, so don't publish the code to a public URL before that.

## Files

- `main.bicep`: the template. Parameters: `location`, `namePrefix`, `pythonVersion`,
  `llmApiKey` (secure), `llmBaseUrl`, `llmModel`, `containerNames`, `tags`.
- `main.bicepparam`: parameter values. The API key is read from the `LLM_API_KEY`
  environment variable at deploy time, so it never sits in a file.

Resource names are `<prefix><uniqueString(resourceGroup)>`, so redeploying to the same
resource group updates the same resources instead of creating new ones.

## Deploy

Run these in Git Bash. They need your own `az login`, and they create billable
resources (normally free or a few cents a month at this scale).

```bash
az login
az group create --name rg-ai-reviewer --location centralindia

# Read the key from local.settings.json into this shell only (it is not printed).
export LLM_API_KEY=$(python -c "import json; print(json.load(open('local.settings.json'))['Values']['LLM_API_KEY'])")

# Optional: preview what would change.
az deployment group what-if -g rg-ai-reviewer -f infra/main.bicep -p infra/main.bicepparam

az deployment group create -g rg-ai-reviewer -f infra/main.bicep -p infra/main.bicepparam \
  --query properties.outputs

# Publish the code to the Function App named in the outputs.
func azure functionapp publish <functionAppName> --python
```

Override a parameter on the command line, e.g. `-p infra/main.bicepparam -p llmModel=gemini-flash-latest`.

## Check it builds (no Azure account needed)

```bash
az bicep build --file infra/main.bicep
LLM_API_KEY=dummy az bicep build-params --file infra/main.bicepparam
```

CI runs the same two commands on every pull request (`.github/workflows/ci.yml`, job `bicep`).

## Clean up and budget

- Delete everything: `az group delete --name rg-ai-reviewer --yes --no-wait`
  (permanent: it removes the stored code and reports too).
- Set a budget alert first: Azure Portal → **Cost Management → Budgets** → scope = the
  subscription or `rg-ai-reviewer`, amount e.g. 1 USD/month, alert at 50% and 100%.

## Notes

- Microsoft recommends the newer **Flex Consumption** plan for new function apps, and
  Linux Consumption tops out at Python 3.12. This template keeps Linux Consumption
  because the project plan asks for it; check the current guidance when you deploy.
- No Application Insights is created to keep the footprint minimal; add one if you want
  logs in the portal.
