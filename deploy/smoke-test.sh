#!/usr/bin/env bash
# Generic synthetic smoke test. Usage: bash deploy/smoke-test.sh <base-url>
set -euo pipefail
cd "$(dirname "$0")/.."
BASE_URL="${1:-http://127.0.0.1:8000}"; BASE_URL="${BASE_URL%/}"
TMP_DIR="$(mktemp -d)"; trap 'rm -rf "$TMP_DIR"' EXIT
curl --fail --silent --show-error "$BASE_URL/health" >/dev/null
curl --fail --silent --show-error "$BASE_URL/app/" >/dev/null
SLICE1="${SLICE1:-demo-data/slice-1.dcm}"; SLICE2="${SLICE2:-demo-data/slice-2.dcm}"
if [[ ! -f "$SLICE1" || ! -f "$SLICE2" ]]; then
  python3 scripts/make_synthetic_dicom.py "$TMP_DIR/demo-data" >/dev/null
  SLICE1="$TMP_DIR/demo-data/slice-1.dcm"; SLICE2="$TMP_DIR/demo-data/slice-2.dcm"
fi
CASE_JSON="$(curl --fail --silent --show-error -X POST "$BASE_URL/cases" -H 'Content-Type: application/json' -d '{"name":"Synthetic smoke test"}')"
CASE_ID="$(printf '%s' "$CASE_JSON" | python3 -c 'import json,sys; print(json.load(sys.stdin)["case_id"])')"
curl --fail --silent --show-error -X POST "$BASE_URL/cases/$CASE_ID/upload" -F "files=@$SLICE1" -F "files=@$SLICE2" >/dev/null
curl --fail --silent --show-error "$BASE_URL/cases/$CASE_ID/series" >/dev/null
curl --fail --silent --show-error "$BASE_URL/cases/$CASE_ID/preview" >/dev/null
curl --fail --silent --show-error -X POST "$BASE_URL/cases/$CASE_ID/analyze" -H 'Content-Type: application/json' -d '{}' > "$TMP_DIR/analysis.json"
curl --fail --silent --show-error "$BASE_URL/cases/$CASE_ID/report" >/dev/null
curl --fail --silent --show-error -X POST "$BASE_URL/cases/$CASE_ID/review/start" -H 'Content-Type: application/json' -d '{}' >/dev/null
curl --fail --silent --show-error -X POST "$BASE_URL/cases/$CASE_ID/review/accept" -H 'Content-Type: application/json' -d '{"reviewer_id":"smoke-reviewer","comments":["Synthetic smoke test only."]}' >/dev/null
curl --fail --silent --show-error "$BASE_URL/cases?q=Synthetic%20smoke&limit=20&offset=0" > "$TMP_DIR/history.json"
curl --fail --silent --show-error "$BASE_URL/cases/$CASE_ID/audit" > "$TMP_DIR/audit.json"
python3 - "$CASE_ID" "$TMP_DIR/analysis.json" "$TMP_DIR/history.json" "$TMP_DIR/audit.json" <<'PY'
import json, sys
case_id = sys.argv[1]
analysis = json.load(open(sys.argv[2], encoding="utf-8"))
history = json.load(open(sys.argv[3], encoding="utf-8"))
audit = json.load(open(sys.argv[4], encoding="utf-8"))
assert analysis["status"] == "requires_review", analysis
assert analysis["triage"]["requires_human_approval"] is True
assert any(c["case_id"] == case_id for c in history["cases"]), history
assert [e["action"] for e in audit["events"]][-1] == "triage_approved", audit
print(f"Smoke test passed for {case_id}: upload -> analyze -> report -> review -> history -> audit")
PY
