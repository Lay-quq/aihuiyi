#!/usr/bin/env sh
set -eu

APP_USER="${POSTGRES_APP_USER:-parliament_app}"
APP_PASSWORD="${POSTGRES_APP_PASSWORD:-parliament_app}"
DB_NAME="${POSTGRES_DB:-parliament}"

case "$APP_USER" in
  *[!a-zA-Z0-9_]*|"")
    echo "POSTGRES_APP_USER must contain only letters, numbers, and underscores" >&2
    exit 1
    ;;
esac

case "$DB_NAME" in
  *[!a-zA-Z0-9_]*|"")
    echo "POSTGRES_DB must contain only letters, numbers, and underscores" >&2
    exit 1
    ;;
esac

export APP_USER APP_PASSWORD DB_NAME

psql -v ON_ERROR_STOP=1 --username "$POSTGRES_USER" --dbname "$DB_NAME" \
  -v app_user="$APP_USER" \
  -v app_password="$APP_PASSWORD" <<'SQL'
SELECT CASE
  WHEN NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = :'app_user')
    THEN format('CREATE ROLE %I LOGIN PASSWORD %L', :'app_user', :'app_password')
  ELSE format('ALTER ROLE %I WITH LOGIN PASSWORD %L', :'app_user', :'app_password')
END
\gexec
SQL

psql -v ON_ERROR_STOP=1 --username "$POSTGRES_USER" --dbname "$DB_NAME" \
  -c "ALTER DATABASE \"$DB_NAME\" SET app.current_organization_id = '';" \
  -c "GRANT CONNECT ON DATABASE \"$DB_NAME\" TO \"$APP_USER\";" \
  -c "GRANT USAGE, CREATE ON SCHEMA public TO \"$APP_USER\";" \
  -c "ALTER DEFAULT PRIVILEGES IN SCHEMA public GRANT SELECT, INSERT, UPDATE, DELETE ON TABLES TO \"$APP_USER\";"
