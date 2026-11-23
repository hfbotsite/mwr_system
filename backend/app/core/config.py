"""Application settings loaded from environment / .env file."""

from functools import lru_cache

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """Core runtime configuration for the TGI backend."""

    database_url: str = "postgresql+asyncpg://tgi:tgi@localhost:5432/tgi"
    redis_url: str = "redis://localhost:6379/0"
    # Placeholder until ACCESS_CONTROL.md is filled (see DECISION_LOG tech item 4)
    internal_api_key: str = "change-me-internal-key"
    app_env: str = "dev"

    model_config = SettingsConfigDict(
        env_file=(".env", "../.env"),
        env_file_encoding="utf-8",
        extra="ignore",
    )


@lru_cache
def get_settings() -> Settings:
    return Settings()
