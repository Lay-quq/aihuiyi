from collections.abc import Generator

from sqlalchemy import create_engine, event
from sqlalchemy import inspect, text
from sqlalchemy.orm import DeclarativeBase, Session, sessionmaker

from app.core.config import get_settings


class Base(DeclarativeBase):
    pass


TENANT_TABLES = (
    "sessions",
    "agents",
    "evidence_items",
    "rounds",
    "agent_statements",
    "interventions",
    "votes",
    "reports",
    "model_calls",
    "audit_logs",
    "model_connections",
    "model_definitions",
)

settings = get_settings()
connect_args = {"check_same_thread": False, "timeout": 60} if settings.database_url.startswith("sqlite") else {}
engine = create_engine(settings.database_url, pool_pre_ping=True, connect_args=connect_args)
SessionLocal = sessionmaker(bind=engine, autoflush=False, autocommit=False, expire_on_commit=False)


if settings.database_url.startswith("sqlite"):
    @event.listens_for(engine, "connect")
    def set_sqlite_pragmas(dbapi_connection, connection_record) -> None:
        cursor = dbapi_connection.cursor()
        cursor.execute("PRAGMA busy_timeout=60000")
        cursor.execute("PRAGMA journal_mode=WAL")
        cursor.execute("PRAGMA foreign_keys=ON")
        cursor.close()


def get_db() -> Generator[Session, None, None]:
    db = SessionLocal()
    try:
        yield db
    finally:
        clear_tenant_context(db)
        db.close()


def init_db() -> None:
    from app.models import entities  # noqa: F401

    Base.metadata.create_all(bind=engine)
    if settings.database_url.startswith("sqlite"):
        ensure_sqlite_dev_columns()
    if settings.database_url.startswith("postgresql"):
        ensure_postgres_migrations()
        ensure_postgres_rls()


def set_tenant_context(db: Session, organization_id: str | None) -> None:
    if not settings.database_url.startswith("postgresql"):
        return
    db.execute(
        text("SELECT set_config('app.current_organization_id', :organization_id, false)"),
        {"organization_id": organization_id or "default"},
    )


def clear_tenant_context(db: Session) -> None:
    if not settings.database_url.startswith("postgresql"):
        return
    try:
        db.execute(text("SELECT set_config('app.current_organization_id', '', false)"))
    except Exception:
        db.rollback()


def ensure_postgres_rls() -> None:
    with engine.begin() as connection:
        for table_name in TENANT_TABLES:
            connection.execute(text(f"ALTER TABLE {table_name} ENABLE ROW LEVEL SECURITY"))
            connection.execute(text(f"ALTER TABLE {table_name} FORCE ROW LEVEL SECURITY"))
            connection.execute(text(f"DROP POLICY IF EXISTS tenant_isolation ON {table_name}"))
            connection.execute(
                text(
                    f"""
                    CREATE POLICY tenant_isolation ON {table_name}
                    USING (organization_id = NULLIF(current_setting('app.current_organization_id', true), ''))
                    WITH CHECK (organization_id = NULLIF(current_setting('app.current_organization_id', true), ''))
                    """
                )
            )


def ensure_postgres_migrations() -> None:
    with engine.begin() as connection:
        connection.execute(
            text(
                """
                CREATE UNIQUE INDEX IF NOT EXISTS uq_model_call_idempotency_key
                ON model_calls (idempotency_key)
                WHERE idempotency_key <> ''
                """
            )
        )


def ensure_sqlite_dev_columns() -> None:
    inspector = inspect(engine)
    table_names = inspector.get_table_names()
    table_columns = {
        "sessions": {
            "organization_id": "VARCHAR(120) DEFAULT 'default'",
            "model_connection_id": "VARCHAR(40)",
            "delegate_model_id": "VARCHAR(200)",
            "chair_model_id": "VARCHAR(200)",
            "workflow_epoch": "INTEGER DEFAULT 0",
        },
        "agents": {
            "organization_id": "VARCHAR(120) DEFAULT 'default'",
            "avatar_key": "VARCHAR(80) DEFAULT 'persona-01'",
            "persona": "JSON DEFAULT '{}'",
            "skill_prompt": "TEXT DEFAULT ''",
        },
        "evidence_items": {
            "organization_id": "VARCHAR(120) DEFAULT 'default'",
            "evidence_code": "VARCHAR(80) DEFAULT ''",
            "locator": "JSON DEFAULT '{}'",
            "content_hash": "VARCHAR(64) DEFAULT ''",
            "excluded": "BOOLEAN DEFAULT 0",
        },
        "rounds": {
            "organization_id": "VARCHAR(120) DEFAULT 'default'",
            "idempotency_key": "VARCHAR(160) DEFAULT ''",
            "workflow_epoch": "INTEGER DEFAULT 0",
            "error_code": "VARCHAR(120)",
            "last_error": "TEXT",
            "retry_count": "INTEGER DEFAULT 0",
        },
        "agent_statements": {
            "organization_id": "VARCHAR(120) DEFAULT 'default'",
            "context_snapshot_id": "VARCHAR(80) DEFAULT ''",
            "context_hash": "VARCHAR(64) DEFAULT ''",
        },
        "interventions": {
            "organization_id": "VARCHAR(120) DEFAULT 'default'",
        },
        "votes": {
            "organization_id": "VARCHAR(120) DEFAULT 'default'",
            "sealed_payload": "TEXT",
            "revealed_at": "DATETIME",
            "idempotency_key": "VARCHAR(160) DEFAULT ''",
        },
        "reports": {
            "organization_id": "VARCHAR(120) DEFAULT 'default'",
        },
        "model_calls": {
            "organization_id": "VARCHAR(120) DEFAULT 'default'",
            "idempotency_key": "VARCHAR(160) DEFAULT ''",
            "reserved_cents": "INTEGER DEFAULT 0",
            "prompt_version": "VARCHAR(80) DEFAULT ''",
            "context_snapshot_id": "VARCHAR(80)",
            "context_hash": "VARCHAR(64)",
        },
        "audit_logs": {
            "organization_id": "VARCHAR(120) DEFAULT 'default'",
        },
        "model_connections": {
            "organization_id": "VARCHAR(120) DEFAULT 'default'",
        },
        "model_definitions": {
            "organization_id": "VARCHAR(120) DEFAULT 'default'",
        },
    }
    with engine.begin() as connection:
        for table_name, missing_columns in table_columns.items():
            if table_name not in table_names:
                continue
            existing_columns = {column["name"] for column in inspector.get_columns(table_name)}
            for name, column_type in missing_columns.items():
                if name not in existing_columns:
                    connection.execute(text(f"ALTER TABLE {table_name} ADD COLUMN {name} {column_type}"))
