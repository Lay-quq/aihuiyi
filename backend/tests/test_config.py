import pytest
from pydantic import ValidationError

from app.core.config import Settings


def test_production_rejects_insecure_defaults():
    with pytest.raises(ValidationError) as exc_info:
        Settings(environment="production")
    assert "JWT_SECRET must be set to a strong value" in str(exc_info.value)


def test_production_requires_postgresql_and_real_models():
    with pytest.raises(ValidationError) as exc_info:
        Settings(
            environment="production",
            jwt_secret="x" * 40,
            database_url="sqlite:///tmp.db",
            use_mock_model=True,
        )
    message = str(exc_info.value)
    assert "USE_MOCK_MODEL must be false" in message or "DATABASE_URL must use PostgreSQL" in message


def test_production_requires_runtime_service_environment():
    with pytest.raises(ValidationError) as redis_exc:
        Settings(
            environment="production",
            jwt_secret="x" * 40,
            database_url="postgresql+psycopg://parliament:secret@postgres:5432/parliament",
            use_mock_model=False,
            redis_url="",
            minio_root_password="x" * 24,
        )
    assert "REDIS_URL must be set to a Redis URL" in str(redis_exc.value)

    with pytest.raises(ValidationError) as minio_exc:
        Settings(
            environment="production",
            jwt_secret="x" * 40,
            database_url="postgresql+psycopg://parliament:secret@postgres:5432/parliament",
            use_mock_model=False,
        )
    assert "MINIO_ROOT_PASSWORD must be set to a strong value" in str(minio_exc.value)


def test_production_accepts_required_secure_settings():
    settings = Settings(
        environment="production",
        jwt_secret="x" * 40,
        database_url="postgresql+psycopg://parliament:secret@postgres:5432/parliament",
        use_mock_model=False,
        minio_root_password="x" * 24,
    )
    assert settings.environment == "production"
