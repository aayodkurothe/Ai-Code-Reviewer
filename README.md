# AI Code Reviewer

[![CI](https://github.com/aayodkurothe/Ai-Code-Reviewer/actions/workflows/ci.yml/badge.svg)](https://github.com/aayodkurothe/Ai-Code-Reviewer/actions/workflows/ci.yml)

A serverless code review assistant. Send it a source file and it combines **static
analysis** (ruff + bandit) with an **LLM review** (Google Gemini, free tier) to return a
structured report: a score, a summary, and a ranked list of issues with line numbers and
concrete fixes. Built on **Azure Functions** (Python) with **Blob Storage**, designed to
run entirely on free tiers.

---

## The problem

Linters are precise but narrow: they flag `os.system(...)` but can't explain the attack
or suggest a better design. LLMs explain well but can miss things, invent line numbers,
or return text a program can't use. This project uses both:

- the tools supply **reliable findings**,
- the LLM **confirms, explains, ranks and extends** them,
- a schema makes the result **machine-readable**, ready for a UI or a CI check.

## Features

- **Hybrid review**: ruff (bugs, undefined names, unused code) and bandit (security)
  run first; their findings go to the LLM as context. Every issue is tagged with its
  `source` (`ruff`, `bandit` or `llm`), and tool findings are never silently dropped.
- **Structured output**: the LLM must answer with JSON validated by Pydantic
  (`severity`, `category`, `line`, `title`, `explanation`, `suggestion`, `score`).
  Invalid JSON is retried once with the error; if it still fails, the raw text is kept
  and `parse_error: true` is returned.
- **Caching**: identical code + model + file type returns the saved report instantly
  (`"cached": true`) without an LLM call. `?force=true` re-reviews.
- **Resilient**: 60 s timeout and 3 retries on the LLM; provider outages return a clear
  `503 "LLM temporarily unavailable, try again"`, not a generic 500.
- **Web UI**: one self-contained HTML page at `/api/ui`, with no framework and no build step.
- **Event-driven reviews**: upload a file to the `incoming-code` blob container and a
  blob trigger writes its report to `review-reports`; no HTTP call needed. Runs locally
  on the free Azurite emulator.
- **Storage that works anywhere**: Azure Blob Storage when configured, otherwise a local
  folder (kept outside the repo so the Functions host doesn't restart mid-request).
- **Secure by default**: the API needs a function key on Azure (`AUTH_LEVEL`
  setting); only the web UI page is public.
- **Pull request bot**: a GitHub Action sends the changed code files of a PR to the
  deployed reviewer, posts one comment with a table of issues, and fails the check on
  any High issue.
- **Tested and CI'd**: 92 offline tests (LLM, tools and GitHub API mocked), ruff lint,
  Python 3.11–3.13 matrix, plus a Bicep compile check on every pull request.
- **Infrastructure as Code**: a Bicep template and an equivalent `az` deploy script.

## Architecture

```mermaid
flowchart LR
    client["Client<br/>curl · web UI · CI"] -->|"POST /api/review-code"| fn["Azure Function<br/>function_app.py"]
    upload["File uploaded to<br/>incoming-code"] -->|"blob trigger"| fn
    fn --> validate["Validate input<br/>sanitise filename"]
    validate --> cache{"Cache hit?<br/>SHA-256 of code"}
    cache -->|yes| cached["Saved report<br/>cached: true"]
    cache -->|no| static["Static analysis<br/>ruff + bandit<br/>analyzers.py"]
    static --> llm["LLM review<br/>Gemini via OpenAI-compatible API<br/>llm.py"]
    llm --> schema{"Valid JSON?<br/>Pydantic, schemas.py"}
    schema -->|"no: retry once"| llm
    schema -->|yes| store[("Storage<br/>local folder or Azure Blob<br/>storage.py")]
    store --> result["JSON response<br/>score · summary · issues"]
    cached --> result
```

Request flow (the HTTP endpoint and the blob trigger share `pipeline.py`):

1. Validate the body, cap the size (50,000 characters), sanitise the filename.
2. Hash code + model + extension and check the cache (`cache.py`).
3. Python files: run ruff and bandit on a temp copy (`analyzers.py`), normalise findings.
4. Ask the LLM for a JSON review, with numbered code lines and the tool findings (`llm.py`).
5. Validate against the schema (`schemas.py`), re-add any dropped tool finding, sort High → Low.
6. Save the code and the full report (`storage.py`), update the cache, return the summary.

## Tech stack

| Area | Choice |
|---|---|
| Runtime | Azure Functions v4, Python v2 programming model (3.11–3.13) |
| LLM | Google Gemini free tier (`gemini-flash-lite-latest`) via the `openai` SDK |
| Static analysis | ruff, bandit |
| Validation | Pydantic v2 |
| Storage | Azure Blob Storage / local filesystem |
| Frontend | Plain HTML + CSS + JavaScript |
| Tests / CI | pytest, GitHub Actions |
| IaC | Bicep |

Switching LLM provider only takes three settings (`LLM_API_KEY`, `LLM_BASE_URL`,
`LLM_MODEL`); any OpenAI-compatible endpoint works.

## Project structure

```
├── function_app.py        # triggers (thin): review-code, get-report, ui, blob trigger
├── pipeline.py            # the review pipeline shared by HTTP and blob triggers
├── llm.py                 # prompt, LLM call, JSON parsing, retry, merge with tool findings
├── schemas.py             # Pydantic models: Issue, Review
├── analyzers.py           # ruff + bandit runners and normalisation
├── cache.py               # SHA-256 review cache
├── storage.py             # Azure Blob or local folder
├── utils.py               # safe_name
├── ui.html                # web UI served by /api/ui
├── samples/buggy.py       # file with planted bugs
├── scripts/review.sh      # send a file to the function with curl
├── scripts/upload_blob.py # upload a file to incoming-code and wait for its report
├── scripts/deploy-azure.sh / cleanup-azure.sh   # create / delete the Azure resources
├── scripts/pr_review.py   # the PR review bot (run by pr-review.yml)
├── tests/                 # pytest suite (offline)
├── infra/                 # Bicep template + parameters
├── docs/                  # sample report and API response
└── .github/workflows/     # ci.yml (lint + tests), pr-review.yml (PR bot)
```

## Run it locally (free)

**Prerequisites:** Python 3.11+, [Azure Functions Core Tools v4](https://learn.microsoft.com/azure/azure-functions/functions-run-local),
and a free Gemini API key from [Google AI Studio](https://aistudio.google.com/apikey).
No Azure account needed.

```bash
git clone https://github.com/aayodkurothe/Ai-Code-Reviewer.git
cd Ai-Code-Reviewer
python -m venv .venv
source .venv/Scripts/activate        # macOS/Linux: source .venv/bin/activate
pip install -r requirements-dev.txt

cp local.settings.sample.json local.settings.json
# edit local.settings.json and paste your key into LLM_API_KEY (this file is git-ignored)

func start
```

Then, in a second terminal:

```bash
bash scripts/review.sh samples/buggy.py            # review a file
FORCE=1 bash scripts/review.sh samples/buggy.py    # skip the cache
```

or open **http://localhost:7071/api/ui** in a browser.

Reports are written to `~/ai-reviewer-data` (set `LOCAL_DATA_DIR` to change it). Set
`AZURE_STORAGE_CONNECTION_STRING` to use Blob Storage instead, e.g.
`UseDevelopmentStorage=true` with the Azurite emulator.

### Event-driven reviews with Azurite (optional, free)

The blob trigger needs a storage account. Locally that is **Azurite**, Microsoft's free
Storage emulator; no Azure account needed. Without it, the app simply runs HTTP-only
(the trigger is only registered when `AzureWebJobsStorage` is set, because the
Functions host won't start with a non-HTTP trigger and no storage).

1. Install and start Azurite (keep its data outside the repo):

   ```bash
   npm install -g azurite          # or install the "Azurite" VS Code extension
   azurite --silent --skipApiVersionCheck --location ~/azurite-data
   ```

2. In `local.settings.json`, set:

   ```json
   "AzureWebJobsStorage": "UseDevelopmentStorage=true",
   "AZURE_STORAGE_CONNECTION_STRING": "UseDevelopmentStorage=true"
   ```

   The second line makes reports go to Azurite too; leave it out to keep them in
   `~/ai-reviewer-data`.

3. `func start`. The startup list now includes `review_uploaded_blob: blobTrigger`.

4. Upload a file and wait for its report:

   ```bash
   python scripts/upload_blob.py samples/buggy.py
   ```

   ```
   Uploaded samples\buggy.py -> incoming-code/buggy.py; waiting for the report...
   Report: review-reports/20261214_214617-22d420a4-buggy.py.json
   Score: 25  parse_error: False
     High   line 10 [bandit] B605: start process with a shell
     High   line 5 [llm] ZeroDivisionError on empty list
     Medium line 8 [bandit] B105: hardcoded password string
   ```

   You can also upload with Azure Storage Explorer. Reports from the trigger contain
   `"trigger": "blob"` and `"source_blob"`. Non-UTF-8, empty or oversized files are
   skipped (see the function logs). If the LLM is down, the runtime retries the blob
   (5 attempts by default).

### Tests

```bash
python -m pytest        # 71 tests, no network, API key or Azurite needed
python -m ruff check .
```

## Deploy to Azure

> **Status:** `scripts/deploy-azure.sh` has been run on a real subscription (Azure for
> Students): the live endpoint reviews files, reports land in Blob Storage and the blob
> trigger works. The Bicep template is compiled in CI but not deployed.
> Azure for Students only allows some regions: use `LOCATION=japaneast bash scripts/deploy-azure.sh`.
> On a new subscription, register the providers once:
> `az provider register -n Microsoft.Storage; az provider register -n Microsoft.Web`.

Everything fits in free tiers: a storage account (`code-files`, `review-reports`,
`review-cache`, `incoming-code` containers) and a Linux Consumption Function App.
No Azure OpenAI, no Application Insights. Use **one** of the two ways:

```bash
az login                              # your own login
bash scripts/deploy-azure.sh          # asks before creating anything
```

The script reads the LLM key from `local.settings.json` (never printed), creates or
updates the resources, sets the app settings (`AUTH_LEVEL=function`), publishes the code
with `func azure functionapp publish`, and smoke-tests the live URL with the function
key. Names are saved in the git-ignored `.azure-names.env`, so re-running it updates the
same resources. `bash scripts/cleanup-azure.sh` deletes the whole resource group.

Or declaratively with Bicep ([infra/README.md](infra/README.md)):

```bash
az group create --name rg-ai-reviewer --location centralindia
export LLM_API_KEY=...   # read from local.settings.json; never commit it
az deployment group create -g rg-ai-reviewer -f infra/main.bicep -p infra/main.bicepparam
func azure functionapp publish <functionAppName> --python
```

Set a budget alert before deploying: Azure Portal → **Cost Management → Budgets**,
e.g. 1 USD/month with alerts at 50% and 100%.

### Pull request bot

`.github/workflows/pr-review.yml` runs on every pull request. Once the app is deployed,
add two repository secrets (**Settings → Secrets and variables → Actions → New
repository secret**):

| Secret | Value |
|---|---|
| `REVIEWER_URL` | `https://<function-app>.azurewebsites.net` (`FUNC_URL` in `.azure-names.env`) |
| `REVIEWER_KEY` | `az functionapp keys list -g <rg> -n <app> --query functionKeys.default -o tsv` |

Until they exist the job passes with a "skipping" notice (PRs from forks are skipped
too: GitHub doesn't give them secrets). The bot reviews up to 15 changed `.py`, `.js`,
`.ts`, `.java` and `.go` files, keeps one comment up to date across pushes, and fails
the check if any issue is **High**.

## API

| Method | Route | Purpose |
|---|---|---|
| `POST` | `/api/review-code[?force=true]` | Review a file. Body: `{"filename": "...", "code_content": "..."}` |
| `GET` | `/api/get-report?report_filename=...` | Full saved report |
| `GET` | `/api/ui` | Web UI (always public) |

On Azure, `review-code` and `get-report` need the function key: header
`x-functions-key: <key>` (or `?code=<key>`). Locally, `func start` never checks keys.
`AUTH_LEVEL=anonymous` turns the key off, but anyone with the URL could then spend your
LLM quota.

```bash
curl -X POST http://localhost:7071/api/review-code \
  -H "Content-Type: application/json" \
  -d '{"filename": "app.py", "code_content": "import os\nos.system(input())\n"}'
```

Response (shortened; full example in [docs/sample-response.json](docs/sample-response.json)):

```json
{
  "status": "success",
  "report_filename": "20261214_193942-98d09222-buggy.py.json",
  "cached": false,
  "parse_error": false,
  "static_analysis": { "ruff": "ok", "bandit": "ok" },
  "summary": "The provided code contains critical security vulnerabilities, ...",
  "score": 25,
  "severity_counts": { "High": 2, "Medium": 0, "Low": 1 },
  "issues": [
    {
      "severity": "High",
      "category": "security",
      "line": 10,
      "title": "B605: start process with a shell / Command Injection",
      "explanation": "Passing untrusted input directly from input() into os.system ...",
      "suggestion": "Use the subprocess module with a list of arguments and shell=False.",
      "source": "bandit"
    }
  ]
}
```

The saved report ([docs/sample-report.json](docs/sample-report.json)) also contains the
raw tool findings, model name, token usage and a SHA-256 of the code.

| Status | Meaning |
|---|---|
| 400 | Body is not JSON, or `filename` / `code_content` missing |
| 401 | Missing or wrong function key (Azure only) |
| 413 | Code longer than 50,000 characters |
| 503 | LLM unavailable after retries (rate limit, timeout, provider 5xx). Try again |
| 500 | Unexpected error (details only in the function logs) |

## Screenshots

Web UI (`/api/ui`) showing the review of `samples/buggy.py` (score, summary, strengths,
issues grouped by severity):

![Web UI reviewing samples/buggy.py](docs/screenshots/ui.jpg)

The PR review bot's comment on a pull request (one table of issues per changed file):

![PR review bot comment](docs/screenshots/pr-review.jpg)

## Limitations

- **Free-tier LLM**: Gemini's free tier has rate limits and occasional 503s; reviews
  take roughly 5–20 seconds. LLM findings can be wrong, so treat them as suggestions.
- **Static analysis is Python-only**; other languages get an LLM-only review.
- **One file at a time**: no cross-file context, max 50,000 characters.
- **Shared function key**: anyone holding the key can use the API; there are no
  per-user accounts or quotas. Rotate the key if it leaks.
- **Cache never expires**: a changed prompt needs `?force=true` to refresh old results.
  Re-uploading identical code to `incoming-code` reuses the cached report, so no new
  report file appears.
- **Blob trigger latency**: the default (polling) blob trigger can take minutes to fire
  on a Consumption plan in Azure; locally with Azurite it fires within seconds.

## Future work

- Turn on the PR bot (add the `REVIEWER_URL` / `REVIEWER_KEY` secrets and open a test PR).
- Move from Linux Consumption (retiring 2028) to Flex Consumption.
- Event Grid-based blob trigger for faster pickup.
- Inline PR review comments on the changed lines instead of one summary comment.
- Key Vault reference for the API key with a managed identity.
- Flex Consumption plan (Microsoft's recommended plan for new function apps).
- More analyzers (ESLint, Semgrep) for other languages; cache expiry; multi-file reviews.

## License

[MIT](LICENSE)
