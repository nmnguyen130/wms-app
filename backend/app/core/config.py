from functools import lru_cache
from typing import Literal

from pydantic import SecretStr, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict
from sqlalchemy.engine import URL


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    PROJECT_NAME: str = "WMS Backend API"
    VERSION: str = "0.1.0"
    ENVIRONMENT: Literal["development", "testing", "production"] = "development"
    API_V1_STR: str = "/api/v1"
    DEBUG: bool = False
    ENABLE_RLS: bool = False

    ALLOWED_ORIGINS: str = "http://localhost:3000,http://localhost:8000"
    MAX_REQUEST_BODY_BYTES: int = 1_048_576

    RATE_LIMIT_ENABLED: bool = True
    RATE_LIMIT_DEFAULT: str = "600/minute"
    RATE_LIMIT_LOGIN: str = "30/minute"
    RATE_LIMIT_REFRESH: str = "60/minute"

    POSTGRES_USER: str = "wms_app"
    POSTGRES_PASSWORD: SecretStr | None = None
    POSTGRES_HOST: str = "localhost"
    POSTGRES_PORT: int = 5432
    POSTGRES_DB: str = "wms"
    DATABASE_URL: SecretStr | None = None

    REDIS_URL: str = "redis://localhost:6379/0"

    JWT_SECRET: SecretStr = SecretStr("change-me-to-a-long-random-secret-at-least-32-bytes")
    ACCESS_TOKEN_EXPIRE_MINUTES: int = 30
    REFRESH_TOKEN_EXPIRE_DAYS: int = 7

    AI_ENABLED: bool = True
    AI_PROVIDER: Literal["disabled", "openai_compatible", "gemini"] = "disabled"
    AI_BASE_URL: str = ""
    AI_API_KEY: SecretStr | None = None
    AI_MODEL: str = "gemini-2.5-flash"
    AI_VISION_MODEL: str = "gemini-2.5-flash"
    AI_TIMEOUT_SECONDS: float = 30.0
    AI_MAX_OUTPUT_TOKENS: int = 2048
    AI_RATE_LIMIT_COPILOT: str = "30/minute"
    AI_RATE_LIMIT_VISION: str = "10/minute"
    AI_DAILY_TOKEN_BUDGET_PER_WAREHOUSE: int = 500_000
    AI_CACHE_TTL_SECONDS: int = 300
    AI_MAX_UPLOAD_BYTES: int = 5_242_880

    @property
    def is_production(self) -> bool:
        return self.ENVIRONMENT == "production"

    @property
    def cors_origins(self) -> list[str]:
        return [o.strip() for o in self.ALLOWED_ORIGINS.split(",") if o.strip()]

    @property
    def database_url(self) -> str:
        if self.DATABASE_URL is not None and (raw := self.DATABASE_URL.get_secret_value().strip()):
            return raw
        password = self.POSTGRES_PASSWORD.get_secret_value() if self.POSTGRES_PASSWORD else ""
        return URL.create(
            "postgresql+asyncpg",
            username=self.POSTGRES_USER,
            password=password,
            host=self.POSTGRES_HOST,
            port=self.POSTGRES_PORT,
            database=self.POSTGRES_DB,
        ).render_as_string(hide_password=False)

    @model_validator(mode="after")
    def _validate(self) -> "Settings":
        secret = self.JWT_SECRET.get_secret_value().encode()
        if len(secret) < 32:
            raise ValueError("JWT_SECRET must be at least 32 bytes")
        if self.is_production and secret.startswith(b"change-me"):
            raise ValueError("Set a unique JWT_SECRET in production")
        if "*" in self.cors_origins:
            raise ValueError("Wildcard CORS origins are not allowed")
        has_db_url = bool(self.DATABASE_URL and self.DATABASE_URL.get_secret_value().strip())
        has_pg_pass = bool(self.POSTGRES_PASSWORD and self.POSTGRES_PASSWORD.get_secret_value())
        if not has_db_url and not has_pg_pass:
            raise ValueError("DATABASE_URL or POSTGRES_PASSWORD is required")
        return self


@lru_cache
def get_settings() -> Settings:
    return Settings()


settings = get_settings()
