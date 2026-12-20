# AI Code Reviewer — Project Plan & Instructions for Claude

This file is the source of truth for this project. Read it fully before doing anything.
Work through the phases **in order**, one at a time. After each phase: run the tests,
update the "Progress" section at the bottom, and make one git commit.

---

## 1. What this project is

A **serverless AI code review assistant**. A user sends a source file; an Azure Function
runs static analysis plus an LLM review, saves the code and a structured report to storage,
and returns the findings. It is a portfolio project for a student, so it must be:

- **Free to run** (free tiers only — no paid APIs, no Azure OpenAI).
- **Cloud-based** (deployed on Azure Functions + Azure Blob Storage).
- **Easy to understand** (clear code, comments where non-obvious, good README).

### How it works (request flow)

```
Client (curl / web UI / GitHub Action)
        │  POST /api/review-code  {filename, code_content}
        ▼
Azure Function (Python v2 model)  ── function_app.py
        │ 1. validate input, sanitise filename
        │ 2. cache check (SHA-256 of code) ─────────────► storage.py
        │ 3. static analysis (ruff + bandit, Python only) ─► analyzers.py
        │ 4. LLM review with static findings as context ──► llm.py ──► Gemini API
        │ 5. validate LLM JSON against schema ─────────────► schemas.py
        │ 6. save code + report ───────────────────────────► storage.py
        ▼                                                    (local folder or Azure Blob)
JSON response: summary + list of issues (severity, line, category, suggestion)

GET /api/get-report?report_filename=...   → full saved report
```

---

## 2. Current state (already done — do not redo)

- `function_app.py` — two HTTP endpoints: `POST /api/review-code`, `GET /api/get-report`.
  Auth level is ANONYMOUS for local use.
- `llm.py` — calls any OpenAI-compatible API via the `openai` library. Settings:
  `LLM_API_KEY`, `LLM_BASE_URL`, `LLM_MODEL`. Currently returns free text, not JSON.
- `storage.py` — saves/loads to Azure Blob if `AZURE_STORAGE_CONNECTION_STRING` is set,
  otherwise to a local folder (`LOCAL_DATA_DIR`, default `~/ai-reviewer-data`).
- `test_local.py` — 4 offline tests (no network, no key needed).
- `review.sh` — sends a file to the local function with curl.
- `samples/buggy.py` — sample file with planted bugs.
- Local run works end to end with `func start` + `bash review.sh samples/buggy.py`.

---

## 3. Environment & hard constraints

- **OS:** Windows, using **Git Bash**. Use bash syntax. Python venv is at `.venv`
  (activate with `source .venv/Scripts/activate`). Use `python`, not `python3`.
- **Python:** 3.13 locally. Azure Functions deploy target: 3.11 or 3.12 (check what
  Azure Functions supports at deploy time and set it in the deploy script).
- **LLM:** Google Gemini free tier, OpenAI-compatible endpoint
  `https://generativelanguage.googleapis.com/v1beta/openai/`.
  Working model: `gemini-flash-lite-latest`. `gemini-flash-latest` often returns 503.
  Free tier has rate limits and occasional 503s — code must handle these gracefully.
- **Data folder must stay OUTSIDE the project folder.** The Functions host restarts when
  files in the project folder change, which kills in-flight requests. Never write runtime
  data, caches or logs inside the repo.
- `AzureWebJobsStorage` is empty locally; the "Unable to create client for
  AzureWebJobsStorage" warning is expected and harmless for HTTP functions. The Blob
  trigger (Phase 7) needs Azurite locally (`UseDevelopmentStorage=true`).

## 4. Rules for Claude

1. **Never commit secrets.** `local.settings.json`, `.env`, any key or connection string
   must stay git-ignored. Before every commit, run `git status` and confirm.
2. **Never print or log the API key.**
3. **Ask the user before** anything that creates cloud resources, costs money, needs
   their login (`az login`, GitHub secrets), or deletes files/resources.
4. Keep every phase working locally before moving on. Run `python -m pytest` after each
   phase; all tests must pass. Tests must not call the real Gemini API — mock it.
5. Small, readable code. Prefer the standard library. Only add a dependency when the
   phase needs it, and add it to `requirements.txt`.
6. One commit per phase with a clear message, e.g. `Phase 2: structured JSON output`.
7. If something in this plan turns out to be wrong (API changed, model renamed), fix it
   sensibly, note what changed in the Progress section, and continue.

---

## 5. Phases

### Phase 1 — Cleanup and proper tests
- Move tests to `tests/` and convert to **pytest** (`pytest` in a new
  `requirements-dev.txt`). Keep them offline.
- Add a test for `safe_name` by importing it (move `safe_name` into a small `utils.py`
  so it can be tested without `azure.functions`).
- Set OpenAI client `timeout=60` and `max_retries=3` in `llm.py`; on final failure
  return a clear error (HTTP 503 with `"LLM temporarily unavailable, try again"`),
  not a generic 500.
- Commit `host.json` if not already committed.
- **Done when:** `python -m pytest` passes; local review still works.

### Phase 2 — Structured JSON output
- Create `schemas.py` with Pydantic models:
  - `Issue`: `severity` (High/Medium/Low), `category` (bug, security, performance,
    style, maintainability, design), `line` (int or null), `title`, `explanation`,
    `suggestion`.
  - `Review`: `summary` (str), `strengths` (list[str]), `issues` (list[Issue]),
    `score` (int 0–100).
- Change the prompt to require JSON matching the schema; use `response_format` JSON
  mode if Gemini's OpenAI endpoint supports it, otherwise instruct strongly and strip
  ``` fences before parsing.
- Validate with Pydantic. On invalid JSON: retry once with the error message; if it
  still fails, store the raw text and return `"parse_error": true`.
- Response returns `summary`, `score`, counts per severity, and the issues list.
- Tests: valid JSON parses; fenced JSON parses; invalid JSON triggers fallback.
- **Done when:** reviewing `samples/buggy.py` returns a structured issues list.

### Phase 3 — Hybrid review: static analysis + LLM
- Create `analyzers.py` that runs **ruff** and **bandit** on Python files (write the
  code to a temp file outside the repo, run via `subprocess` with JSON output,
  timeout 30 s, delete the temp file).
- Normalise findings to the `Issue` shape with `source: "ruff" | "bandit"`.
- Pass the static findings to the LLM as context: ask it to confirm, explain, rank,
  and add anything the tools missed. Mark each final issue with `source`
  (`ruff`, `bandit`, `llm`).
- Skip analyzers gracefully for non-Python files or if a tool is missing.
- Tests: analyzer output normalisation (use saved sample JSON, no subprocess in tests).
- **Done when:** the report for `buggy.py` includes the bandit findings for the
  hardcoded password and `os.system`.

### Phase 4 — Caching
- Compute SHA-256 of `code_content` (+ model name). Store an index
  `cache/<hash>.json` pointing to the report.
- If found, return the cached report with `"cached": true` and skip the LLM call.
- Add `?force=true` query param to bypass the cache.
- Tests: second identical request does not call the LLM (mock).

### Phase 5 — Simple web UI
- Add `GET /api/ui` that serves a single self-contained HTML page (inline CSS/JS):
  textarea + filename field + "Review" button, calls `/api/review-code`, shows score,
  summary, and issues grouped by severity with colour badges.
- No frameworks, no build step.
- **Done when:** opening `http://localhost:7071/api/ui` works in a browser.

### Phase 6 — Deploy to Azure (ASK THE USER FIRST)
- Create `scripts/deploy-azure.sh` that creates **only**: resource group, storage
  account (+ containers `code-files`, `review-reports`), Linux Consumption Function App.
  **No Azure OpenAI.** Saves names to git-ignored `.azure-names.env`.
- Sets app settings: `LLM_API_KEY` (read from `local.settings.json`, never echoed),
  `LLM_BASE_URL`, `LLM_MODEL`, `AZURE_STORAGE_CONNECTION_STRING`.
- Switch HTTP auth level to `FUNCTION` when deployed (make it configurable via an
  `AUTH_LEVEL` setting or keep ANONYMOUS only for `/api/ui` and document it).
- Publish with `func azure functionapp publish`. Test the live URL with the function key.
- Add `scripts/cleanup-azure.sh` (`az group delete`) and document budget alerts.
- The user must run `az login` themselves; pause and ask them.
- **Done when:** the live endpoint reviews `samples/buggy.py` and the report appears
  in Blob Storage.

### Phase 7 — Blob trigger (event-driven review)
- Add a function triggered when a file is uploaded to `incoming-code`; it reviews the
  file and writes the report to `review-reports`.
- Local testing needs Azurite: document `npm i -g azurite` or the VS Code Azurite
  extension and `AzureWebJobsStorage=UseDevelopmentStorage=true`.
- **Done when:** uploading a file to `incoming-code` produces a report.

### Phase 8 — GitHub Actions
- `.github/workflows/ci.yml`: on push/PR, set up Python, install deps, run pytest.
- `.github/workflows/pr-review.yml`: on pull request, find changed code files
  (`.py`, `.js`, `.ts`, `.java`, `.go`), send each to the deployed function
  (URL and key from repo secrets `REVIEWER_URL`, `REVIEWER_KEY`), and post one PR
  comment with a markdown table of issues. Fail the check if any **High** issue.
- Tell the user exactly which secrets to add in GitHub settings (they add them).
- **Done when:** a test PR gets an automatic review comment.

### Phase 9 — Infrastructure as Code
- `infra/main.bicep` describing the same resources as Phase 6, with parameters.
- Document `az deployment group create` usage in README. Keep the bash script too.

### Phase 10 — Polish for portfolio
- README: problem, features, architecture diagram (Mermaid), tech stack, setup
  (local free version + Azure), API examples, screenshots placeholders, limitations,
  future work.
- `docs/` with a sample report JSON.
- Optional (only if free): Key Vault reference for `LLM_API_KEY` with Managed Identity.

---

## 6. Final target folder structure

```
Ai-Code-Reviewer/
├── CLAUDE.md
├── README.md
├── function_app.py        # HTTP + blob-trigger endpoints only (thin)
├── llm.py                 # LLM client + prompts
├── schemas.py             # Pydantic models
├── analyzers.py           # ruff + bandit runners
├── storage.py             # local folder / Azure Blob
├── cache.py               # SHA-256 cache
├── utils.py               # safe_name etc.
├── ui.html                # served by /api/ui
├── host.json
├── requirements.txt
├── requirements-dev.txt
├── local.settings.sample.json
├── samples/
├── tests/
├── scripts/  (deploy-azure.sh, cleanup-azure.sh, review.sh)
├── infra/    (main.bicep)
├── docs/
└── .github/workflows/ (ci.yml, pr-review.yml)
```

---

## 7. Progress (Claude: update this after every phase)

- [x] Base version working locally (Gemini + local storage)
- [x] Phase 1 — Cleanup and tests (branch `phase-1-cleanup-tests`)
- [x] Phase 2 — Structured JSON output (branch `phase-2-structured-json`)
- [x] Phase 3 — Static analysis + LLM (branch `phase-3-static-analysis`)
- [x] Phase 4 — Caching (branch `phase-4-caching`)
- [x] Phase 5 — Web UI (branch `phase-5-web-ui`)
- [x] Phase 6 — Azure deployment: deployed 2026-12-20 (branch `phase-6-azure-deploy`);
  live review of `samples/buggy.py` works and the report is in Blob Storage
- [x] Phase 7 — Blob trigger: done locally with Azurite (branch `phase-7-blob-trigger`)
  and verified on real Azure Storage (2026-12-20)
- [x] Phase 8 — GitHub Actions: CI workflow (branch `phase-8-ci`) and PR review bot
  (branch `phase-6-azure-deploy`); live on PR #10 with the `REVIEWER_URL`/`REVIEWER_KEY` secrets
- [x] Phase 9 — Bicep IaC (branch `phase-9-bicep`): written and compiled in CI, **not deployed**
- [x] Phase 10 — Portfolio polish (branch `phase-10-polish`)

### Notes / changes from plan
- Phase 1: tests import `function_app` directly (the `azure-functions` package is in the
  venv) and call the handlers with `func.HttpRequest`, so the endpoints are tested too.
  `tests/conftest.py` points storage at a temp folder and sets fake LLM settings.
- Phase 1: the installed `openai` package uses `httpx2`, not `httpx`; tests build fake
  timeout errors with it. `LLMUnavailable` is raised for timeouts, connection errors,
  429 and 5xx after the client's own 3 retries.
- Phase 1: if an old `func start` is still holding port 7071, run
  `func start --port 7072` and `FUNC_URL=http://localhost:7072 bash scripts/review.sh ...`.
- Phase 2: Gemini's OpenAI endpoint accepts `response_format={"type": "json_object"}`
  (checked live with `gemini-flash-lite-latest`); fence stripping is kept as a fallback.
  Code is sent with line-number prefixes (`  12| ...`) so the model's `line` values are
  accurate. Severity/category case is normalised (`"high"` → `"High"`).
- Phase 2: the API response field `review_summary` was replaced by `summary`, `score`,
  `severity_counts`, `issues` and `parse_error`. Saved reports have `review` (validated
  object) and, only on parse failure, `raw_review`.
- Phase 3: ruff and bandit are in `requirements.txt` (they must run on Azure too) and
  are run as `python -m ruff` / `python -m bandit` so no PATH setup is needed. Ruff uses
  rules `E4,E7,E9,F,B` with `--isolated` (no line-length noise).
- Phase 3: the local Functions host sets `PYTHONPATH` with `:` separators on Windows,
  which made bandit crash. `analyzers._child_env()` rebuilds `PYTHONPATH` from the
  worker's `sys.path` with `os.pathsep`, which also keeps Azure's `.python_packages`.
- Phase 3: tool findings are never lost: if the LLM drops one, `llm.merge_static_findings`
  adds the tool's version back (covered = same line and same source or category). On
  `parse_error` the response still returns the tool findings. `.gitignore` `data/` was
  anchored to `/data/` so `tests/data/` fixtures are tracked.
- Phase 4: the cache key also includes the file extension (it decides whether ruff/bandit
  run), so it is SHA-256 of model + extension + code. Index entries live in a separate
  `review-cache` container (auto-created; Phase 6 deploy should create it too) as
  `<hash>.json` → `{"report_filename": ...}`. Parse-error results are not cached. Reports
  now store `code_sha256`. Responses have `"cached": true|false`.
- Phase 5: `GET /api/ui` serves `ui.html` (read from next to `function_app.py`, so it
  must be deployed with the app). The response now also includes `strengths`. The page
  has an optional "Function key" field (sent as `x-functions-key`, stored in the
  browser's localStorage) ready for Phase 6, and a "force" checkbox for `?force=true`.
  Checked in Chrome against the local host: buggy.py renders score, summary, strengths
  and High/Low groups with bandit/llm source badges.
- Phases 6 and 7 skipped on 2026-12-15 at the user's request: Azure access is pending.
  Phases 8 (CI only), 9 (Bicep written, not deployed) and 10 were done before them.
- Phase 8: `ci.yml` runs `ruff check` + `pytest` on Python 3.11, 3.12 and 3.13 for every
  PR and for pushes to `main`; no secrets needed. A project `ruff.toml` pins the lint
  rules (`E4,E7,E9,F,B`) because a global ruff config on the dev machine enables many
  more. `pr-review.yml` is left for after Phase 6 (needs `REVIEWER_URL`/`REVIEWER_KEY`).
- Phase 9: `infra/main.bicep` + `infra/main.bicepparam` (the key comes from the
  `LLM_API_KEY` env var via `readEnvironmentVariable`, never a file). Also creates the
  `review-cache` (Phase 4) and `incoming-code` (Phase 7) containers. `az`/Bicep are not
  installed on the dev machine, so the CI job `bicep` compiles both files on GitHub's
  runner instead (no login). Usage is in `infra/README.md`. Microsoft now recommends
  Flex Consumption for new apps; the template keeps Linux Consumption (Y1) per the plan,
  so re-check at deploy time. When Phase 6 is done, deploy-azure.sh should match it.
- Phase 10: README rewritten (problem, features, Mermaid diagram, stack, local + Azure
  setup, API, screenshot placeholders, limitations, future work). `review.sh` moved to
  `scripts/review.sh` (new `FORCE=1` option). `docs/sample-report.json` is a real report
  for `samples/buggy.py`; `docs/sample-response.json` is built from it. Added
  `.funcignore` so publishing uploads only the app files (keeps `ui.html`).
  Optional Key Vault + Managed Identity skipped: needs Azure access.
- Phase 7 (done 2026-12-15, after 8–10, while waiting for Azure access): the review
  pipeline moved from `function_app.py` to `pipeline.py` so HTTP and blob triggers share
  it. `review_uploaded_blob` triggers on `incoming-code/{name}` (connection
  `AzureWebJobsStorage`) and writes `review-reports/<id>-<name>.json` with
  `"trigger": "blob"` and `"source_blob"`. Non-UTF-8 / empty / oversized blobs are
  skipped; `LLMUnavailable` is re-raised so the runtime retries (poison queue after 5).
- Phase 7: with a blob trigger present and `AzureWebJobsStorage` empty, the local host
  fails at startup ("Secret initialization from Blob storage failed"). So the trigger is
  only registered when an `AzureWebJobsStorage*` setting is non-empty; without Azurite
  the app is HTTP-only as before. The check is case-insensitive: Windows upper-cases
  env var names (`AZUREWEBJOBSSTORAGE`), which a first version missed.
- Phase 7: Azurite 3.38.0 installed with `npm i -g azurite` (its `.cmd` is in
  `%APPDATA%\npm`, which is not on Git Bash's PATH). Run with `--skipApiVersionCheck`
  (the blob SDK is newer than Azurite's API version) and `--location ~/azurite-data`.
  Env vars override `local.settings.json` in Core Tools, so the test used
  `AzureWebJobsStorage=UseDevelopmentStorage=true AZURE_STORAGE_CONNECTION_STRING=... func start`.
  Verified: `scripts/upload_blob.py samples/buggy.py` → report in Azurite with B605,
  B105 and the ZeroDivisionError; re-upload reuses the cached report.
- Phase 6 + 8 prep (2026-12-20, GitHub access only, still no Azure): `AUTH_LEVEL` setting
  (default `function`; local `func start` ignores keys anyway), `/api/ui` always
  anonymous. `scripts/deploy-azure.sh` creates RG, storage (+4 containers via
  `az storage container-rm`, no key needed), Linux Consumption app (no App Insights),
  sets app settings from a temp JSON file (`--settings @file`, `-o none`) so secrets are
  never on a command line or printed, publishes, smoke-tests. `scripts/cleanup-azure.sh`
  asks for the RG name typed back. `review.sh` takes `FUNC_KEY` (sent via `-H @-`).
  Bicep also sets `AUTH_LEVEL=function`. `.gitattributes` keeps `*.sh` LF.
  PR bot = `scripts/pr_review.py` (stdlib only, tested with mocks): lists PR files via
  the API, reviews up to 15 code files (retries 429/5xx), edits one marker comment,
  exits 1 on any High; skips with a notice when the secrets are missing (so it passes
  until deploy). `az functionapp keys list` gives the key for `REVIEWER_KEY`.
- Phase 6 deployed (2026-12-20, subscription "Azure for Students"): the app is
  `aireview-func-c75b79` in resource group `rg-ai-reviewer-jp`, `japaneast`, Linux
  Consumption, Python 3.12 (remote build). Things that differed from the plan:
  (1) a new subscription has `Microsoft.Storage` and `Microsoft.Web` unregistered
  (`SubscriptionNotFound`); fixed once with `az provider register`.
  (2) Azure for Students has a region policy allowing only eastasia, austriaeast,
  koreacentral, japaneast and indiasouthcentral, so the default `centralindia` fails
  with `RequestDisallowedByAzure`; the script's default is still `centralindia`, so use
  `LOCATION=japaneast` on a fresh run. An empty `rg-ai-reviewer` (centralindia) was left
  from the failed first try: delete it with `az group delete -n rg-ai-reviewer`.
  (3) `az` is not on Git Bash's PATH: `export PATH="$PATH:/c/Program Files/Microsoft SDKs/Azure/CLI2/wbin"`.
  Linux Consumption works but Azure says it ends 2028-09-30; Flex Consumption is the
  recommended plan for new apps (future work).
- Phase 7 on Azure: uploading `blob-proof.py` to `incoming-code` produced a report in
  `review-reports` within ~10 minutes (Consumption polls slowly). Re-uploading code that
  was already reviewed reuses the cached report, so no new file appears.
- Phase 8 live (2026-12-20): PR #10 got the bot comment. The first run failed on a false
  High from the LLM (it misread a correct slice); fixed by clearer code. Bandit B101
  (`assert`) is now dropped for test files in `analyzers.py`. Reviews are cached by code
  hash, so unchanged files keep their old cached report until `?force=true` or an edit.
  The Function App was republished with `func azure functionapp publish`.
- Still to do: merge the PR, optionally delete the empty `rg-ai-reviewer` group
  (centralindia), set an Azure budget alert, consider Flex Consumption.
