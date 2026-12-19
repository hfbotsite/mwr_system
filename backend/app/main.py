"""TGI backend application entry point (create_app factory).

Fail-fast rules (ACCESS_CONTROL.md, MVP-001b):

* In any non-dev environment an empty, default or too-short
  (``MIN_INTERNAL_KEY_LENGTH``) ``internal_api_key`` raises RuntimeError at
  startup (module-level ``app = create_app()`` runs during import, so
  uvicorn refuses to boot with insecure settings).
* In any non-dev environment interactive docs (Swagger/ReDoc/OpenAPI JSON)
  are disabled.
"""

from fastapi import FastAPI

from app.api.v1.health import router as health_router
from app.api.v1.router import router as api_v1_router
from app.core.config import Settings, get_settings

DEFAULT_INTERNAL_KEY = "change-me-internal-key"

# Fail-fast minimum length in non-dev environments (review MVP-002a).
MIN_INTERNAL_KEY_LENGTH = 32


def validate_security_settings(settings: Settings) -> None:
    """Fail fast on insecure configuration in non-dev environments."""
    if settings.app_env == "dev":
        return
    if not settings.internal_api_key or settings.internal_api_key == DEFAULT_INTERNAL_KEY:
        raise RuntimeError(
            "INTERNAL_API_KEY must be set to a strong, non-default value "
            f"when APP_ENV={settings.app_env!r} (got "
            f"{'an empty key' if not settings.internal_api_key else 'the default key'})"
        )
    if len(settings.internal_api_key) < MIN_INTERNAL_KEY_LENGTH:
        raise RuntimeError(
            "INTERNAL_API_KEY must be at least "
            f"{MIN_INTERNAL_KEY_LENGTH} characters long when "
            f"APP_ENV={settings.app_env!r} "
            f"(got {len(settings.internal_api_key)} characters)"
        )


def create_app(settings: Settings | None = None) -> FastAPI:
    """Build the FastAPI application for the given (or resolved) settings."""
    settings = settings or get_settings()
    validate_security_settings(settings)

    docs_enabled = settings.app_env == "dev"

    from contextlib import asynccontextmanager

    @asynccontextmanager
    async def lifespan(_: FastAPI):
        # D-079: the AI publishing pipeline loop lives in the API process
        # (0 = disabled — the default for tests and bare local runs; the
        # deployment sets AI_PIPELINE_POLL_SECONDS in .env).
        loop_task = None
        if settings.ai_pipeline_poll_seconds > 0:
            import asyncio

            from app.core.db import get_session_factory
            from app.services.ai_pipeline import ai_pipeline_loop

            loop_task = asyncio.create_task(
                ai_pipeline_loop(get_session_factory())
            )
        yield
        if loop_task is not None:
            loop_task.cancel()
            import contextlib

            with contextlib.suppress(asyncio.CancelledError):
                await loop_task

    app = FastAPI(
        title="TGI Backend",
        version="0.1.0",
        description="Travel Growth Intelligence platform backend",
        docs_url="/docs" if docs_enabled else None,
        redoc_url="/redoc" if docs_enabled else None,
        openapi_url="/openapi.json" if docs_enabled else None,
        lifespan=lifespan,
    )

    # Public: no authentication
    app.include_router(health_router)

    # /api/v1: per-endpoint auth (sessions / service key) — see router.py
    app.include_router(api_v1_router)
    return app


app = create_app()
