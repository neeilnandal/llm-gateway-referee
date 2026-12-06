#!/usr/bin/env bash
# Smoke test against a running gateway. Usage: scripts/smoke_test.sh http://localhost:8080 <api-key>
set -euo pipefail
BASE="${1:-http://localhost:8080}"
KEY="${2:?api key required}"

code() { curl -s -o /dev/null -w '%{http_code}' "$@"; }

echo "healthz: $(code "$BASE/healthz")"
[ "$(code "$BASE/healthz")" = "200" ]

echo "no key -> $(code -X POST -d '{"prompt":"hi"}' "$BASE/v1/complete")"
[ "$(code -X POST -d '{"prompt":"hi"}' "$BASE/v1/complete")" = "401" ]

body=$(curl -s -X POST -H "X-API-Key: $KEY" -d '{"prompt":"ECHO: pay NL91ABNA0417164300"}' "$BASE/v1/complete")
echo "redact -> $body"
echo "$body" | grep -q '"REDACT"'
if echo "$body" | grep -q 'NL91ABNA'; then echo "IBAN leaked"; exit 1; fi

echo "block -> $(code -X POST -H "X-API-Key: $KEY" -d '{"prompt":"ECHO: no","require_json_keys":["summary"]}' "$BASE/v1/complete")"
[ "$(code -X POST -H "X-API-Key: $KEY" -d '{"prompt":"ECHO: no","require_json_keys":["summary"]}' "$BASE/v1/complete")" = "422" ]

echo "smoke test passed"
