"""Application settings loaded from environment / .env file."""

from functools import lru_cache

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """Core runtime configuration for the TGI backend."""

    database_url: str = "postgresql+asyncpg://tgi:tgi@localhost:5432/tgi"
    redis_url: str = "redis://localhost:6379/0"
    # Shared key for trusted internal services (bot, workers). In non-dev
    # environments the default value fails fast at startup (app.main).
    internal_api_key: str = "change-me-internal-key"
    app_env: str = "dev"
    # Session lifetime for human principals (see ACCESS_CONTROL.md, MVP-001b).
    session_ttl_days: int = 7

    model_config = SettingsConfigDict(
        env_file=(".env", "../.env"),
        env_file_encoding="utf-8",
        extra="ignore",
    )


@lru_cache
def get_settings() -> Settings:
    return Settings()
