from functools import lru_cache
from typing import Literal

from pydantic import SecretStr, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict
from sqlalchemy.engine import URL, make_url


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

    ALLOWED_ORIGINS: str = "http://localhost:3000,http://localhost:8000"
    CORS_ALLOW_CREDENTIALS: bool = False

    # Rate limits: "count/period" e.g. 600/minute, 30/minute
    RATE_LIMIT_ENABLED: bool = True
    RATE_LIMIT_DEFAULT: str = "600/minute"
    RATE_LIMIT_LOGIN: str = "30/minute"
    RATE_LIMIT_REFRESH: str = "60/minute"

    # App DB role (subject to RLS)
    POSTGRES_USER: str = "wms_app"
    POSTGRES_PASSWORD: SecretStr | None = None
    POSTGRES_HOST: str = "localhost"
    POSTGRES_PORT: int = 5432
    POSTGRES_DB: str = "wms"
    DATABASE_URL: str = ""  # optional full URL for app
    DATABASE_POOL_SIZE: int = 10
    DATABASE_MAX_OVERFLOW: int = 20

    # Owner DB role (BYPASSRLS) - migrations, system jobs, super-admin
    POSTGRES_OWNER_USER: str = "wms_owner"
    POSTGRES_OWNER_PASSWORD: SecretStr | None = None
    DATABASE_URL_OWNER: str = ""
    DATABASE_OWNER_POOL_SIZE: int = 5
    DATABASE_OWNER_MAX_OVERFLOW: int = 5

    REDIS_URL: str = "redis://localhost:6379/0"

    JWT_SECRET: SecretStr = SecretStr("change-me-to-a-long-random-secret-at-least-32-bytes")
    JWT_ISSUER: str = "wms-backend"
    JWT_AUDIENCE: str = "wms-api"
    ACCESS_TOKEN_EXPIRE_MINUTES: int = 30
    REFRESH_TOKEN_EXPIRE_DAYS: int = 7

    MAX_FAILED_LOGIN_ATTEMPTS: int = 5
    ACCOUNT_LOCKOUT_MINUTES: int = 15
    MAX_REQUEST_BODY_BYTES: int = 1_048_576

    @property
    def cors_origins(self) -> list[str]:
        return [o.strip() for o in self.ALLOWED_ORIGINS.split(",") if o.strip()]

    def _build_url(self, user: str, password: str | None) -> str:
        if not password:
            raise ValueError(f"Password required for user {user}")
        return URL.create(
            "postgresql+asyncpg",
            username=user,
            password=password,
            host=self.POSTGRES_HOST,
            port=self.POSTGRES_PORT,
            database=self.POSTGRES_DB,
        ).render_as_string(hide_password=False)

    @model_validator(mode="after")
    def validate_settings(self) -> "Settings":
        secret = self.JWT_SECRET.get_secret_value().encode()
        if len(secret) < 32:
            raise ValueError("JWT_SECRET must be at least 32 bytes")

        if "*" in self.cors_origins:
            raise ValueError("Wildcard CORS origins are not allowed")

        # App URL
        if self.DATABASE_URL:
            if make_url(self.DATABASE_URL).drivername != "postgresql+asyncpg":
                raise ValueError("DATABASE_URL must use postgresql+asyncpg")
        else:
            pwd = self.POSTGRES_PASSWORD.get_secret_value() if self.POSTGRES_PASSWORD else None
            self.DATABASE_URL = self._build_url(self.POSTGRES_USER, pwd)

        # Owner URL
        if self.DATABASE_URL_OWNER:
            if make_url(self.DATABASE_URL_OWNER).drivername != "postgresql+asyncpg":
                raise ValueError("DATABASE_URL_OWNER must use postgresql+asyncpg")
        else:
            owner_pwd = (
                self.POSTGRES_OWNER_PASSWORD.get_secret_value()
                if self.POSTGRES_OWNER_PASSWORD
                else (self.POSTGRES_PASSWORD.get_secret_value() if self.POSTGRES_PASSWORD else None)
            )
            self.DATABASE_URL_OWNER = self._build_url(self.POSTGRES_OWNER_USER, owner_pwd)

        return self


@lru_cache
def get_settings() -> Settings:
    return Settings()


settings = get_settings()
