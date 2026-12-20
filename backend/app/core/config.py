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
    # Router bot (MVP-004). bot_token empty → the bot process exits cleanly
    # (warning + exit 0); BOT_USERNAME is the public link target for share
    # links; MINI_APP_URL empty → the Mini App menu button is hidden.
    bot_token: str = ""
    bot_username: str = "wti_travel_bot"
    mini_app_url: str = ""
    # Media storage (MVP-013): the raw MEDIA_STORAGE_DIR env var is the
    # single source (read directly in media_storage.py — a Settings field
    # would silently diverge from it; see the module comment there).
    # Telegram Mini App (MVP-006): initData auth_date older than this many
    # seconds is rejected as stale (replay protection).
    miniapp_initdata_ttl_seconds: int = 86400
    # LLM adapter (MVP-017, D-008: Z.ai GLM via OpenAI-compatible API).
    # Secrets live in .env only (never UI/DB); LLM_ENABLED=true without a
    # key fails fast (validate in the adapter). Default: off (manual mode).
    llm_enabled: bool = False
    llm_api_key: str = ""
    llm_base_url: str = ""
    llm_model: str = "glm-4.6"
    # Scheduled ingestion (MVP-011): seconds between automatic RSS ingestion
    # cycles in the bot process; 0 disables the scheduler (manual ingest only).
    ingest_interval_seconds: int = 0
    # D-079: the AI publishing pipeline loop inside the API process.
    # 0 = disabled (tests and local runs without the conveyor).
    ai_pipeline_poll_seconds: int = 0
    # D-085: a cobalt-compatible media extractor (e.g. a self-hosted
    # cobalt instance) — POST {"url": …} → {"status": "tunnel"|"redirect",
    # "url": …}. Used when a source post has no directly downloadable
    # media. Empty = the extractor step is skipped.
    media_extractor_url: str = ""
    media_extractor_api_key: str = ""  # e.g. "Api-Key <uuid>" (optional)

    model_config = SettingsConfigDict(
        env_file=(".env", "../.env"),
        env_file_encoding="utf-8",
        extra="ignore",
    )


@lru_cache
def get_settings() -> Settings:
    return Settings()
