"""create_app factory: fail-fast rules and docs-off in non-dev environments."""

import pytest

from app.core.config import Settings
from app.main import create_app


def test_prod_with_default_key_fails_fast() -> None:
    settings = Settings(app_env="prod", internal_api_key="change-me-internal-key")
    with pytest.raises(RuntimeError, match="INTERNAL_API_KEY"):
        create_app(settings)


def test_prod_with_empty_key_fails_fast() -> None:
    settings = Settings(app_env="prod", internal_api_key="")
    with pytest.raises(RuntimeError, match="INTERNAL_API_KEY"):
        create_app(settings)


def test_staging_with_default_key_fails_fast() -> None:
    settings = Settings(app_env="staging", internal_api_key="change-me-internal-key")
    with pytest.raises(RuntimeError):
        create_app(settings)


def test_prod_with_strong_key_docs_disabled() -> None:
    settings = Settings(app_env="prod", internal_api_key="x" * 40)
    app = create_app(settings)
    assert app.docs_url is None
    assert app.redoc_url is None
    assert app.openapi_url is None


def test_dev_docs_enabled() -> None:
    app = create_app(Settings(app_env="dev", internal_api_key="change-me-internal-key"))
    assert app.docs_url == "/docs"
    assert app.redoc_url == "/redoc"
    assert app.openapi_url == "/openapi.json"
