#!/usr/bin/env bash
set -euo pipefail

cd "$(dirname "$0")/.."
BACKUP_DIR="${1:-}"
CONFIRM="${2:-}"
if [[ -z "$BACKUP_DIR" || "$CONFIRM" != "--yes" ]]; then
  echo "Usage: deploy/restore.sh backups/<timestamp> --yes" >&2
  echo "Restore replaces the current database and uploads." >&2
  exit 2
fi
[[ -f "$BACKUP_DIR/postgres.dump" && -f "$BACKUP_DIR/uploads.tar.gz" ]] || {
  echo "Backup files not found in $BACKUP_DIR" >&2
  exit 2
}
if [[ -f "$BACKUP_DIR/SHA256SUMS" ]]; then
  (cd "$BACKUP_DIR" && sha256sum --check SHA256SUMS)
fi

COMPOSE=(docker compose --env-file deploy/.env -f compose.oracle.yaml)
"${COMPOSE[@]}" up -d postgres
"${COMPOSE[@]}" stop caddy api || true

"${COMPOSE[@]}" exec -T postgres sh -c \
  'pg_restore -U "$POSTGRES_USER" -d "$POSTGRES_DB" --clean --if-exists --no-owner' \
  < "$BACKUP_DIR/postgres.dump"

"${COMPOSE[@]}" run --rm --no-deps --entrypoint sh api -c \
  'find /app/backend/uploads -mindepth 1 -delete && tar -xzf - -C /app/backend' \
  < "$BACKUP_DIR/uploads.tar.gz"

"${COMPOSE[@]}" up -d
"${COMPOSE[@]}" ps
echo "Restore complete. Run deploy/smoke-test.sh before announcing the URL."
