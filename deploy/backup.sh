#!/usr/bin/env bash
set -euo pipefail

cd "$(dirname "$0")/.."
COMPOSE=(docker compose --env-file deploy/.env -f compose.oracle.yaml)
RETENTION_DAYS="${BACKUP_RETENTION_DAYS:-14}"
STAMP="$(date -u +%Y%m%dT%H%M%SZ)"
DEST="backups/$STAMP"
mkdir -p "$DEST"

"${COMPOSE[@]}" exec -T postgres sh -c \
  'pg_dump -U "$POSTGRES_USER" -d "$POSTGRES_DB" --format=custom' \
  > "$DEST/postgres.dump"
"${COMPOSE[@]}" exec -T api tar -czf - -C /app/backend uploads \
  > "$DEST/uploads.tar.gz"
git rev-parse HEAD > "$DEST/git-revision.txt" 2>/dev/null || true
(cd "$DEST" && sha256sum postgres.dump uploads.tar.gz > SHA256SUMS)

# Local backups are not disaster recovery. Copy $DEST off the VM regularly.
find backups -mindepth 1 -maxdepth 1 -type d -mtime +"$RETENTION_DAYS" \
  -exec rm -rf {} +

echo "Backup written to $DEST"
echo "Copy it off the VM; a backup only on the same disk does not survive VM loss."
