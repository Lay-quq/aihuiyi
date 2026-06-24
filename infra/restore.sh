#!/usr/bin/env sh
set -eu

if [ "${1:-}" = "" ]; then
  echo "Usage: infra/restore.sh <backup-dir>" >&2
  exit 2
fi

BACKUP_DIR="$1"
test -f "$BACKUP_DIR/postgres.sql"
test -f "$BACKUP_DIR/backend_storage.tgz"
test -f "$BACKUP_DIR/minio_data.tgz"

docker compose exec -T postgres psql -U "${POSTGRES_USER:-parliament}" -d "${POSTGRES_DB:-parliament}" < "$BACKUP_DIR/postgres.sql"
docker run --rm -v aihuiyi_backend_storage:/data -v "$(pwd)/$BACKUP_DIR:/backup" alpine:3.20 sh -c "rm -rf /data/* && tar xzf /backup/backend_storage.tgz -C /data"
docker run --rm -v aihuiyi_minio_data:/data -v "$(pwd)/$BACKUP_DIR:/backup" alpine:3.20 sh -c "rm -rf /data/* && tar xzf /backup/minio_data.tgz -C /data"

printf 'Restore completed from %s\n' "$BACKUP_DIR"
