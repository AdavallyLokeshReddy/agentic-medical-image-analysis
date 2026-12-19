#!/usr/bin/env bash
set -euo pipefail

cd "$(dirname "$0")/.."
TARGET_REVISION="${1:-$(cat .deploy-previous-revision 2>/dev/null || true)}"
if [[ -z "$TARGET_REVISION" ]]; then
  echo "Usage: bash deploy/rollback.sh <git-revision>" >&2
  exit 2
fi

COMPOSE=(docker compose --env-file deploy/.env -f compose.oracle.yaml)
bash deploy/backup.sh
git checkout --detach "$TARGET_REVISION"
"${COMPOSE[@]}" build api
"${COMPOSE[@]}" up -d
"${COMPOSE[@]}" ps
echo "Code rolled back to $(git rev-parse HEAD). Persistent volumes were preserved."
