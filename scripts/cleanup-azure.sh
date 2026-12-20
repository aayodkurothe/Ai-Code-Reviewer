#!/usr/bin/env bash
# Delete everything scripts/deploy-azure.sh created: the whole resource group.
# PERMANENT: the stored code files and review reports are deleted too.
#
# Usage: bash scripts/cleanup-azure.sh   (asks you to type the resource group name)
set -euo pipefail
cd "$(dirname "$0")/.."

NAMES_FILE=.azure-names.env
[ -f "$NAMES_FILE" ] || { echo "No $NAMES_FILE: nothing deployed from this folder."; exit 0; }
# shellcheck disable=SC1090
source "$NAMES_FILE"
command -v az >/dev/null || { echo "Azure CLI (az) not found." >&2; exit 1; }
az account show -o none 2>/dev/null || { echo "Not logged in to Azure. Run: az login" >&2; exit 1; }

if [ "$(az group exists --name "$RESOURCE_GROUP" | tr -d '\r')" != "true" ]; then
  echo "Resource group $RESOURCE_GROUP does not exist (already deleted?)."
  exit 0
fi

echo "This deletes resource group $RESOURCE_GROUP and everything in it:"
az resource list -g "$RESOURCE_GROUP" --query "[].{name:name, type:type}" -o table
read -r -p "Type the resource group name to confirm: " answer
[ "$answer" = "$RESOURCE_GROUP" ] || { echo "Cancelled. Nothing was deleted."; exit 0; }

az group delete --name "$RESOURCE_GROUP" --yes --no-wait
mv "$NAMES_FILE" "$NAMES_FILE.deleted"  # a new deploy then picks fresh names
echo "Deletion started (takes a few minutes). Check with: az group exists --name $RESOURCE_GROUP"
