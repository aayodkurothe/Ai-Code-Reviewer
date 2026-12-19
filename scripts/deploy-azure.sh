#!/usr/bin/env bash
# Phase 6: create the Azure resources and publish the app (Git Bash, Linux or macOS).
#
# Creates ONLY: a resource group, a storage account with the blob containers, and a
# Linux Consumption Function App. No Azure OpenAI, no Application Insights.
# The same resources as infra/main.bicep (use either one, not both).
#
# Before you run it:  az login     (your own login; this script never logs in for you)
#
# Usage:
#   bash scripts/deploy-azure.sh                 # create or update, publish, smoke test
#   LOCATION=westeurope bash scripts/deploy-azure.sh
#   YES=1 bash scripts/deploy-azure.sh           # don't ask for confirmation
#
# Safe to re-run: the generated names are saved in .azure-names.env (git-ignored, no
# secrets in it) and reused, and resources that already exist are left as they are.
# The LLM key is read from local.settings.json and is never printed.
set -euo pipefail
cd "$(dirname "$0")/.."

NAMES_FILE=.azure-names.env
CONTAINERS=(code-files review-reports review-cache incoming-code)

die() { echo "ERROR: $*" >&2; exit 1; }
step() { echo; echo "==> $*"; }

# az on Windows is a Windows program: give it C:/... paths, not /tmp/...
native_path() { if command -v cygpath >/dev/null; then cygpath -m "$1"; else echo "$1"; fi; }

command -v az >/dev/null || die "Azure CLI not found. Install it: https://aka.ms/installazurecli"
command -v func >/dev/null || die "Azure Functions Core Tools (func) not found."
[ -f local.settings.json ] || die "local.settings.json not found (copy local.settings.sample.json)."
az account show -o none 2>/dev/null || die "Not logged in to Azure. Run: az login"

# ---- Names: reuse the saved ones, otherwise generate new globally unique names ----
if [ -f "$NAMES_FILE" ]; then
  # shellcheck disable=SC1090
  source "$NAMES_FILE"
fi
SUFFIX="${SUFFIX:-$(python -c 'import secrets; print(secrets.token_hex(3))')}"
RESOURCE_GROUP="${RESOURCE_GROUP:-rg-ai-reviewer}"
LOCATION="${LOCATION:-centralindia}"
STORAGE_ACCOUNT="${STORAGE_ACCOUNT:-aireview${SUFFIX}}"   # 3-24 lowercase letters/digits
FUNCTION_APP="${FUNCTION_APP:-aireview-func-${SUFFIX}}"
# Linux Consumption supports Python 3.11 and 3.12 (3.13 needs Flex Consumption).
PYTHON_VERSION="${PYTHON_VERSION:-3.12}"

save_names() {
  cat > "$NAMES_FILE" <<EOF
# Written by scripts/deploy-azure.sh. Names only, no secrets. Git-ignored.
SUFFIX=$SUFFIX
RESOURCE_GROUP=$RESOURCE_GROUP
LOCATION=$LOCATION
STORAGE_ACCOUNT=$STORAGE_ACCOUNT
FUNCTION_APP=$FUNCTION_APP
PYTHON_VERSION=$PYTHON_VERSION
FUNC_URL=${FUNC_URL:-}
EOF
}

# ---- LLM settings from local.settings.json (the key stays in this shell variable) ----
read_setting() {
  python -c 'import json,sys; v=json.load(open("local.settings.json",encoding="utf-8"))["Values"]; print(v.get(sys.argv[1]) or sys.argv[2])' "$1" "$2"
}
LLM_API_KEY=$(read_setting LLM_API_KEY "")
LLM_BASE_URL=$(read_setting LLM_BASE_URL "https://generativelanguage.googleapis.com/v1beta/openai/")
LLM_MODEL=$(read_setting LLM_MODEL "gemini-flash-lite-latest")
case "$LLM_API_KEY" in
  "" | PASTE_*) die "Put your real LLM_API_KEY in local.settings.json first." ;;
esac

SUBSCRIPTION=$(az account show --query name -o tsv | tr -d '\r')
cat <<EOF

About to create or update these resources in subscription "$SUBSCRIPTION":
  resource group   $RESOURCE_GROUP ($LOCATION)
  storage account  $STORAGE_ACCOUNT  (Standard_LRS) + containers: ${CONTAINERS[*]}
  function app     $FUNCTION_APP  (Linux Consumption, Python $PYTHON_VERSION)
  LLM              $LLM_MODEL (key from local.settings.json, not shown)
They normally cost nothing or a few cents a month at this scale. Set a budget alert
(see infra/README.md). Delete everything later with: bash scripts/cleanup-azure.sh
EOF
if [ -z "${YES:-}" ]; then
  read -r -p "Continue? [y/N] " answer
  [[ "$answer" =~ ^[Yy]$ ]] || { echo "Nothing was created."; exit 0; }
fi
save_names

# ---- Resources ----
step "Resource group $RESOURCE_GROUP"
az group create --name "$RESOURCE_GROUP" --location "$LOCATION" \
  --tags project=ai-code-reviewer -o none

step "Storage account $STORAGE_ACCOUNT"
if ! az storage account show -g "$RESOURCE_GROUP" -n "$STORAGE_ACCOUNT" -o none 2>/dev/null; then
  az storage account create -g "$RESOURCE_GROUP" -n "$STORAGE_ACCOUNT" -l "$LOCATION" \
    --sku Standard_LRS --kind StorageV2 --access-tier Hot \
    --min-tls-version TLS1_2 --https-only true --allow-blob-public-access false \
    --tags project=ai-code-reviewer -o none
fi

step "Blob containers"
for name in "${CONTAINERS[@]}"; do
  # container-rm works through Azure Resource Manager: no storage key needed here.
  if ! az storage container-rm show -g "$RESOURCE_GROUP" --storage-account "$STORAGE_ACCOUNT" \
      -n "$name" -o none 2>/dev/null; then
    az storage container-rm create -g "$RESOURCE_GROUP" --storage-account "$STORAGE_ACCOUNT" \
      -n "$name" --public-access off -o none
  fi
  echo "  $name"
done

step "Function app $FUNCTION_APP"
if ! az functionapp show -g "$RESOURCE_GROUP" -n "$FUNCTION_APP" -o none 2>/dev/null; then
  az functionapp create -g "$RESOURCE_GROUP" -n "$FUNCTION_APP" \
    --storage-account "$STORAGE_ACCOUNT" --consumption-plan-location "$LOCATION" \
    --os-type Linux --runtime python --runtime-version "$PYTHON_VERSION" \
    --functions-version 4 --disable-app-insights \
    --tags project=ai-code-reviewer -o none
fi
az functionapp update -g "$RESOURCE_GROUP" -n "$FUNCTION_APP" --set httpsOnly=true -o none

step "App settings (values are not printed)"
# Secrets go through a temp file (outside the repo, deleted on exit) rather than the
# command line, and -o none stops az from echoing the settings back.
SETTINGS_FILE=$(mktemp)
trap 'rm -f "$SETTINGS_FILE"' EXIT
STORAGE_CONN=$(az storage account show-connection-string -g "$RESOURCE_GROUP" \
  -n "$STORAGE_ACCOUNT" --query connectionString -o tsv | tr -d '\r')
LLM_API_KEY="$LLM_API_KEY" STORAGE_CONN="$STORAGE_CONN" \
LLM_BASE_URL="$LLM_BASE_URL" LLM_MODEL="$LLM_MODEL" python - "$SETTINGS_FILE" <<'PY'
import json, os, sys
settings = {
    "LLM_API_KEY": os.environ["LLM_API_KEY"],
    "LLM_BASE_URL": os.environ["LLM_BASE_URL"],
    "LLM_MODEL": os.environ["LLM_MODEL"],
    "AZURE_STORAGE_CONNECTION_STRING": os.environ["STORAGE_CONN"],
    "AUTH_LEVEL": "function",  # API needs a function key; /api/ui stays public
}
with open(sys.argv[1], "w", encoding="utf-8") as f:
    json.dump(settings, f)
PY
az functionapp config appsettings set -g "$RESOURCE_GROUP" -n "$FUNCTION_APP" \
  --settings "@$(native_path "$SETTINGS_FILE")" -o none
rm -f "$SETTINGS_FILE"
unset LLM_API_KEY STORAGE_CONN
echo "  LLM_API_KEY, LLM_BASE_URL, LLM_MODEL, AZURE_STORAGE_CONNECTION_STRING, AUTH_LEVEL"

FUNC_URL="https://$(az functionapp show -g "$RESOURCE_GROUP" -n "$FUNCTION_APP" \
  --query defaultHostName -o tsv | tr -d '\r')"
save_names

# ---- Code ----
step "Publish the code (remote build on Azure, can take a few minutes)"
func azure functionapp publish "$FUNCTION_APP" --python

step "Smoke test: review samples/buggy.py on the live URL"
FUNC_KEY=$(az functionapp keys list -g "$RESOURCE_GROUP" -n "$FUNCTION_APP" \
  --query functionKeys.default -o tsv | tr -d '\r')
if FUNC_URL="$FUNC_URL" FUNC_KEY="$FUNC_KEY" FORCE=1 bash scripts/review.sh samples/buggy.py \
    | python -c 'import json,sys; r=json.load(sys.stdin); print("  score:", r.get("score"), "| issues:", r.get("severity_counts"), "| report:", r.get("report_filename")) if "issues" in r else sys.exit("  " + str(r))'
then
  echo "  OK. The report is in the review-reports container of $STORAGE_ACCOUNT."
else
  echo "  The smoke test failed (a cold start or a Gemini 503 is common: wait a minute and"
  echo "  run the review.sh command below)."
fi
unset FUNC_KEY

cat <<EOF

Done.
  Web UI:   $FUNC_URL/api/ui   (paste the function key into the "Function key" field)
  API:      $FUNC_URL/api/review-code   (header x-functions-key: <key>)
  Get the function key (don't commit or share it):
    az functionapp keys list -g $RESOURCE_GROUP -n $FUNCTION_APP --query functionKeys.default -o tsv
  Review a file:
    source $NAMES_FILE
    FUNC_URL=\$FUNC_URL FUNC_KEY=\$(az functionapp keys list -g \$RESOURCE_GROUP -n \$FUNCTION_APP --query functionKeys.default -o tsv) bash scripts/review.sh samples/buggy.py
  List saved reports:
    az storage blob list --account-name $STORAGE_ACCOUNT -c review-reports --auth-mode key --query "[].name" -o tsv
  Delete everything:  bash scripts/cleanup-azure.sh
EOF
