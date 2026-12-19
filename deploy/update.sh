#!/usr/bin/env bash
set -euo pipefail

cd "$(dirname "$0")/.."
TARGET_REF="${1:-origin/main}"
COMPOSE=(docker compose --env-file deploy/.env -f compose.oracle.yaml)

if [[ -n "$(git status --porcelain --untracked-files=no)" ]]; then
  echo "Tracked files have local changes; commit/stash them before updating." >&2
  exit 2
fi

PREVIOUS_REVISION="$(git rev-parse HEAD)"
echo "$PREVIOUS_REVISION" > .deploy-previous-revision
echo "Previous revision: $PREVIOUS_REVISION"

bash deploy/backup.sh
git fetch --tags origin
git checkout --detach "$TARGET_REF"
"${COMPOSE[@]}" build api
"${COMPOSE[@]}" up -d
"${COMPOSE[@]}" ps
echo "Updated to $(git rev-parse HEAD)."
echo "Rollback code with: bash deploy/rollback.sh $PREVIOUS_REVISION"
echo "Database/uploads are not rolled back automatically; use bash deploy/restore.sh only if the update corrupted data."
