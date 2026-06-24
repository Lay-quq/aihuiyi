#!/usr/bin/env sh
set -eu

BACKUP_DIR="${BACKUP_DIR:-./backups/$(date -u +%Y%m%dT%H%M%SZ)}"
mkdir -p "$BACKUP_DIR"

docker compose exec -T postgres pg_dump -U "${POSTGRES_USER:-parliament}" "${POSTGRES_DB:-parliament}" > "$BACKUP_DIR/postgres.sql"
docker run --rm -v aihuiyi_backend_storage:/data:ro -v "$(pwd)/$BACKUP_DIR:/backup" alpine:3.20 sh -c "cd /data && tar czf /backup/backend_storage.tgz ."
docker run --rm -v aihuiyi_minio_data:/data:ro -v "$(pwd)/$BACKUP_DIR:/backup" alpine:3.20 sh -c "cd /data && tar czf /backup/minio_data.tgz ."

printf 'Backup written to %s\n' "$BACKUP_DIR"
