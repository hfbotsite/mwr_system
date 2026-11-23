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
from app.models.seed import seed_identity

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
        await seed_identity(db)
        yield db


@pytest.fixture
async def client(session_factory) -> AsyncIterator[httpx.AsyncClient]:
    """HTTP client wired to the test DB with seeded reference data."""
    async def _override_get_session():
        async with session_factory() as db:
            yield db

    app.dependency_overrides[get_session] = _override_get_session
    async with session_factory() as db:
        await seed_identity(db)

    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as ac:
        yield ac

    app.dependency_overrides.clear()
