#!/usr/bin/env bash
# Usage: bash review.sh samples/buggy.py   (the function must be running: func start)
set -euo pipefail
FILE="${1:?Usage: bash review.sh <file>}"
URL="${FUNC_URL:-http://localhost:7071}"

# Build the JSON safely with python so quotes/newlines in the code are escaped.
PAYLOAD=$(python -c 'import json,sys; print(json.dumps({"filename": sys.argv[1], "code_content": open(sys.argv[1], encoding="utf-8").read()}))' "$FILE")

curl -sS -X POST "$URL/api/review-code" -H "Content-Type: application/json" -d "$PAYLOAD"
echo
