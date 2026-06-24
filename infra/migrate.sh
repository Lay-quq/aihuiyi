#!/usr/bin/env sh
set -eu

POSTGRES_SERVICE="${POSTGRES_SERVICE:-postgres}"
POSTGRES_USER="${POSTGRES_USER:-parliament}"
POSTGRES_DB="${POSTGRES_DB:-parliament}"

for migration in infra/migrations/*.sql; do
  echo "Applying $migration"
  docker compose exec -T "$POSTGRES_SERVICE" psql -v ON_ERROR_STOP=1 -U "$POSTGRES_USER" -d "$POSTGRES_DB" < "$migration"
done

echo "Migrations applied"
