#!/usr/bin/env bash
set -euo pipefail

cd "$(dirname "$0")/.."
BASE_URL="${1:-http://127.0.0.1}"
BASE_URL="${BASE_URL%/}"
COMPOSE=(docker compose --env-file deploy/.env -f compose.oracle.yaml)
TMP_DIR="$(mktemp -d)"
trap 'rm -rf "$TMP_DIR"' EXIT

curl --fail --silent --show-error "$BASE_URL/health" >/dev/null
curl --fail --silent --show-error "$BASE_URL/app/" >/dev/null

# Generate synthetic slices inside the API image so the VM host needs no
# Python medical dependencies. No patient data is involved.
"${COMPOSE[@]}" exec -T api python /app/scripts/make_synthetic_dicom.py /tmp/oracle-smoke-data >/dev/null
API_CONTAINER="$("${COMPOSE[@]}" ps -q api)"
docker cp "$API_CONTAINER:/tmp/oracle-smoke-data/slice-1.dcm" "$TMP_DIR/slice-1.dcm"
docker cp "$API_CONTAINER:/tmp/oracle-smoke-data/slice-2.dcm" "$TMP_DIR/slice-2.dcm"

CASE_JSON="$(curl --fail --silent --show-error -X POST "$BASE_URL/cases" \
  -H 'Content-Type: application/json' \
  -d '{"name":"Oracle synthetic smoke test"}')"
CASE_ID="$(printf '%s' "$CASE_JSON" | python3 -c 'import json,sys; print(json.load(sys.stdin)["case_id"])')"

curl --fail --silent --show-error -X POST "$BASE_URL/cases/$CASE_ID/upload" \
  -F "files=@$TMP_DIR/slice-1.dcm" \
  -F "files=@$TMP_DIR/slice-2.dcm" >/dev/null
curl --fail --silent --show-error -X POST "$BASE_URL/cases/$CASE_ID/analyze" \
  -H 'Content-Type: application/json' -d '{}' > "$TMP_DIR/analysis.json"
curl --fail --silent --show-error "$BASE_URL/cases/$CASE_ID/report" >/dev/null
curl --fail --silent --show-error -X POST "$BASE_URL/cases/$CASE_ID/review/start" \
  -H 'Content-Type: application/json' -d '{}' >/dev/null
curl --fail --silent --show-error -X POST "$BASE_URL/cases/$CASE_ID/review/accept" \
  -H 'Content-Type: application/json' \
  -d '{"reviewer_id":"oracle-smoke-reviewer","comments":["Synthetic smoke test only."]}' >/dev/null
curl --fail --silent --show-error "$BASE_URL/cases?q=Oracle%20synthetic&limit=20&offset=0" \
  > "$TMP_DIR/history.json"
curl --fail --silent --show-error "$BASE_URL/cases/$CASE_ID/audit" \
  > "$TMP_DIR/audit.json"

python3 - "$CASE_ID" "$TMP_DIR/analysis.json" "$TMP_DIR/history.json" "$TMP_DIR/audit.json" <<'PY'
import json
import sys

case_id = sys.argv[1]
analysis = json.load(open(sys.argv[2], encoding="utf-8"))
history = json.load(open(sys.argv[3], encoding="utf-8"))
audit = json.load(open(sys.argv[4], encoding="utf-8"))
assert analysis["status"] == "requires_review", analysis
assert analysis["triage"]["requires_human_approval"] is True
assert any(case["case_id"] == case_id for case in history["cases"]), history
actions = [event["action"] for event in audit["events"]]
assert actions[-1] == "triage_approved", actions
print(f"Smoke test passed for {case_id}: upload -> analyze -> report -> review -> history -> audit")
PY
