from pathlib import Path

from app.core.database import TENANT_TABLES
from app.models import entities  # noqa: F401
from app.core.database import Base


ROOT = Path(__file__).resolve().parents[2]


def test_compose_declares_required_production_services_and_guards():
    compose = (ROOT / "docker-compose.yml").read_text(encoding="utf-8")
    for service in ["postgres:", "redis:", "minio:", "api:", "worker:", "web:", "proxy:"]:
        assert service in compose
    assert "restart: unless-stopped" in compose
    assert "healthcheck:" in compose
    assert "max-size: \"10m\"" in compose
    assert "nginx:1.27-alpine" in compose
    assert "POSTGRES_APP_USER" in compose
    assert "POSTGRES_APP_PASSWORD" in compose
    assert "${POSTGRES_PASSWORD:?POSTGRES_PASSWORD is required}" in compose
    assert "${POSTGRES_APP_PASSWORD:?POSTGRES_APP_PASSWORD is required}" in compose
    assert "${MINIO_ROOT_PASSWORD:?MINIO_ROOT_PASSWORD is required}" in compose
    assert "/docker-entrypoint-initdb.d/010-init-app-user.sh:ro" in compose
    assert "postgresql+psycopg://${POSTGRES_USER" not in compose
    assert "change-me-minio-password" not in compose
    assert "POSTGRES_APP_PASSWORD:-parliament_app" not in compose
    assert "latest" not in compose


def test_env_example_and_backup_restore_artifacts_exist():
    env_example = (ROOT / ".env.example").read_text(encoding="utf-8")
    assert "JWT_SECRET=change-me-in-production" in env_example
    assert "USE_MOCK_MODEL=false" in env_example
    assert "POSTGRES_APP_USER=parliament_app" in env_example
    assert "POSTGRES_APP_PASSWORD=" in env_example
    assert "MINIO_ROOT_PASSWORD=" in env_example
    assert (ROOT / "infra" / "backup.sh").read_text(encoding="utf-8").startswith("#!/usr/bin/env sh")
    assert (ROOT / "infra" / "restore.sh").read_text(encoding="utf-8").startswith("#!/usr/bin/env sh")
    assert (ROOT / "infra" / "migrate.sh").read_text(encoding="utf-8").startswith("#!/usr/bin/env sh")
    assert (ROOT / "infra" / "healthcheck.sh").read_text(encoding="utf-8").startswith("#!/usr/bin/env sh")
    assert (ROOT / "infra" / "postgres" / "init-app-user.sh").read_text(encoding="utf-8").startswith("#!/usr/bin/env sh")
    assert "ssl_certificate" in (ROOT / "infra" / "nginx.https.conf").read_text(encoding="utf-8")


def test_postgres_rls_migration_forces_tenant_policies():
    migration = (ROOT / "infra" / "migrations" / "002_postgres_rls.sql").read_text(encoding="utf-8")
    tenant_tables = set(TENANT_TABLES)
    mapped_tenant_tables = {
        table.name
        for table in Base.metadata.tables.values()
        if "organization_id" in table.columns
    }
    assert tenant_tables == mapped_tenant_tables
    for table in sorted(tenant_tables):
        assert f"'{table}'" in migration
    assert "ENABLE ROW LEVEL SECURITY" in migration
    assert "FORCE ROW LEVEL SECURITY" in migration
    assert "app.current_organization_id" in migration
    assert "WITH CHECK" in migration


def test_model_call_idempotency_migration_enforces_unique_billing_key():
    migration = (ROOT / "infra" / "migrations" / "003_model_call_idempotency.sql").read_text(encoding="utf-8")
    database_py = (ROOT / "backend" / "app" / "core" / "database.py").read_text(encoding="utf-8")
    migrate = (ROOT / "infra" / "migrate.sh").read_text(encoding="utf-8")
    assert "CREATE UNIQUE INDEX IF NOT EXISTS uq_model_call_idempotency_key" in migration
    assert "ON model_calls (idempotency_key)" in migration
    assert "WHERE idempotency_key <> ''" in migration
    assert "ensure_postgres_migrations()" in database_py
    assert "uq_model_call_idempotency_key" in database_py
    assert "infra/migrations/*.sql" in migrate
    assert "ON_ERROR_STOP=1" in migrate


def test_healthcheck_script_can_emit_alerts_for_production_monitoring():
    script = (ROOT / "infra" / "healthcheck.sh").read_text(encoding="utf-8")
    readme = (ROOT / "README.md").read_text(encoding="utf-8")
    assert "REQUIRED_SERVICES" in script
    assert "postgres redis minio api worker web proxy" in script
    assert "ALERT service_unhealthy" in script
    assert "ALERT api_healthcheck_failed" in script
    assert "curl -fsS" in script
    assert "sh infra/healthcheck.sh" in readme
    assert "sh infra/migrate.sh" in readme
