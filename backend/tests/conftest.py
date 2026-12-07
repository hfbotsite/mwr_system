"""Shared pytest fixtures: DB engine, schema, seed, session override, client.

Uses TEST_DATABASE_URL (default sqlite+aiosqlite:///./test.db). If it points
to a PostgreSQL DSN, the same fixtures run against PostgreSQL instead.
"""

import os
from typing import AsyncIterator

import httpx
import pytest
from sqlalchemy.ext.asyncio import (
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)

from app.core.config import get_settings
from app.core.db import get_session
from app.main import app
from app.models import Base
from app.models.seed import (
    seed_consent_types,
    seed_countries,
    seed_crm,
    seed_intents,
)

TEST_DATABASE_URL: str = os.environ.get(
    "TEST_DATABASE_URL", "sqlite+aiosqlite:///./test.db"
)

# The same key the application resolves from Settings/.env.
INTERNAL_KEY = get_settings().internal_api_key

PROTECTED = {"X-Internal-Key": INTERNAL_KEY}


async def create_test_owner(
    session_factory,
    email: str = "owner@example.com",
    password: str = "owner-password-1",
):
    """Create an owner through the real service function; returns (id, email)."""
    from app.services.identity import create_owner

    async with session_factory() as db:
        user = await create_owner(db, email, password)
        return user.id, user.email


async def login(client: httpx.AsyncClient, email: str, password: str) -> httpx.Response:
    """POST /api/v1/auth/login with normalized payload."""
    return await client.post(
        "/api/v1/auth/login", json={"email": email, "password": password}
    )


def bearer(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


async def make_user(
    client: httpx.AsyncClient,
    email: str,
    password: str = "crm-password-1",
    role_codes: list[str] | None = None,
    display_name: str | None = None,
) -> dict:
    """Create a user through the service-key endpoint and log them in.

    Returns {"id", "email", "token"} for role-scoped CRM tests.
    """
    payload = {
        "email": email,
        "password": password,
        "display_name": display_name or email.split("@")[0],
    }
    if role_codes:
        payload["role_codes"] = role_codes
    created = await client.post("/api/v1/users", json=payload, headers=PROTECTED)
    assert created.status_code == 201, created.text
    user = created.json()
    token = (await login(client, email, password)).json()["access_token"]
    return {"id": user["id"], "email": user["email"], "token": token}


@pytest.fixture(autouse=True)
def llm_off(monkeypatch):
    """Tests run offline: the .env may carry LLM_ENABLED=true — force the
    manual mode unless a test explicitly enables it."""
    from app.core.config import get_settings

    monkeypatch.setattr(get_settings(), "llm_enabled", False)


@pytest.fixture(autouse=True)
def bot_offline(monkeypatch):
    """Tests run offline: the .env may carry the live BOT_TOKEN — force it
    empty unless a test sets its own (fake) one, so no test can reach
    Telegram with the real bot (D-046)."""
    from app.core.config import get_settings

    monkeypatch.setattr(get_settings(), "bot_token", "")


@pytest.fixture
async def engine() -> AsyncIterator:
    """Fresh schema per test (drop + create) for full isolation."""
    engine = create_async_engine(TEST_DATABASE_URL, echo=False)
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.drop_all)
        await conn.run_sync(Base.metadata.create_all)
    yield engine
    await engine.dispose()


@pytest.fixture
async def session_factory(engine):
    return async_sessionmaker(engine, expire_on_commit=False)


@pytest.fixture
async def session(session_factory) -> AsyncIterator[AsyncSession]:
    """Seeded session for direct ORM-level tests."""
    async with session_factory() as db:
        await seed_crm(db)
        await seed_countries(db)
        await seed_intents(db)
        await seed_consent_types(db)
        yield db


@pytest.fixture
async def client(session_factory) -> AsyncIterator[httpx.AsyncClient]:
    """HTTP client wired to the test DB with seeded reference data."""
    async def _override_get_session():
        async with session_factory() as db:
            yield db

    app.dependency_overrides[get_session] = _override_get_session
    async with session_factory() as db:
        await seed_crm(db)
        await seed_countries(db)
        await seed_intents(db)
        await seed_consent_types(db)

    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as ac:
        yield ac

    app.dependency_overrides.clear()
