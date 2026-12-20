#!/usr/bin/env bash
# Usage: bash scripts/review.sh samples/buggy.py   (the function must be running: func start)
#        FUNC_URL=http://localhost:7072 bash scripts/review.sh ...   (another port)
#        FORCE=1 bash scripts/review.sh ...                          (skip the cache)
#
# Against the deployed app (function key needed; see scripts/deploy-azure.sh):
#        source .azure-names.env
#        FUNC_URL=$FUNC_URL FUNC_KEY=$(az functionapp keys list -g $RESOURCE_GROUP \
#          -n $FUNCTION_APP --query functionKeys.default -o tsv) bash scripts/review.sh ...
set -euo pipefail
FILE="${1:?Usage: bash scripts/review.sh <file>}"
URL="${FUNC_URL:-http://localhost:7071}"

# Build the JSON safely with python so quotes/newlines in the code are escaped.
PAYLOAD=$(python -c 'import json,sys; print(json.dumps({"filename": sys.argv[1], "code_content": open(sys.argv[1], encoding="utf-8").read()}))' "$FILE")

QUERY=""
if [ -n "${FORCE:-}" ]; then QUERY="?force=true"; fi

# The key goes to curl through a header read from stdin ("-H @-"), so it never
# appears on a command line or in the output.
printf 'x-functions-key: %s\n' "${FUNC_KEY:-}" |
  curl -sS -X POST "$URL/api/review-code$QUERY" \
    -H "Content-Type: application/json" -H @- -d "$PAYLOAD"
echo
