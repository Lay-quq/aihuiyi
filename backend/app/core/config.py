from functools import lru_cache
from pathlib import Path
from tempfile import gettempdir

from pydantic import AnyHttpUrl, Field
from pydantic import model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", env_file_encoding="utf-8", extra="ignore")

    app_name: str = "AI议会亭"
    environment: str = "local"
    database_url: str = f"sqlite:///{Path(gettempdir()).as_posix()}/ai_parliament.db"
    redis_url: str = "redis://redis:6379/0"
    minio_root_user: str = "parliament-minio"
    minio_root_password: str = "change-me-minio-password"
    jwt_secret: str = "change-me-in-production"
    jwt_algorithm: str = "HS256"
    access_token_minutes: int = 60 * 8
    cors_origins: list[str] = Field(default_factory=lambda: ["http://localhost:3000"])

    openai_base_url: AnyHttpUrl | None = None
    openai_api_key: str | None = None
    openai_model: str = "gpt-4.1-mini"
    model_timeout_seconds: int = 45
    model_max_retries: int = 2
    use_mock_model: bool = False

    default_agent_count: int = 7
    default_rounds: int = 3
    max_agent_count: int = 21
    max_rounds: int = 9
    max_budget_cents: int = 1200
    uploads_dir: Path = Path("storage/uploads")
    reports_dir: Path = Path("storage/reports")

    @model_validator(mode="after")
    def validate_production_settings(self) -> "Settings":
        if self.environment.lower() in {"production", "prod"}:
            if self.jwt_secret == "change-me-in-production" or len(self.jwt_secret) < 32:
                raise ValueError("JWT_SECRET must be set to a strong value in production")
            if self.use_mock_model:
                raise ValueError("USE_MOCK_MODEL must be false in production")
            if self.database_url.startswith("sqlite"):
                raise ValueError("DATABASE_URL must use PostgreSQL in production")
            if not self.redis_url or not self.redis_url.startswith("redis"):
                raise ValueError("REDIS_URL must be set to a Redis URL in production")
            if not self.minio_root_user:
                raise ValueError("MINIO_ROOT_USER must be set in production")
            if (
                not self.minio_root_password
                or self.minio_root_password == "change-me-minio-password"
                or len(self.minio_root_password) < 16
            ):
                raise ValueError("MINIO_ROOT_PASSWORD must be set to a strong value in production")
        return self


@lru_cache
def get_settings() -> Settings:
    settings = Settings()
    settings.uploads_dir.mkdir(parents=True, exist_ok=True)
    settings.reports_dir.mkdir(parents=True, exist_ok=True)
    return settings
