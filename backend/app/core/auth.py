"""Request authentication and authorization (principal resolution + RBAC).

Principal kinds (ACCESS_CONTROL.md, MVP-001b):

* ``UserPrincipal``  — a human session: ``Authorization: Bearer <token>``
  resolved to a valid (not expired, not revoked) ``sessions`` row.
* ``ServicePrincipal`` — trusted internal service (bot, background workers)
  authenticated by the shared ``X-Internal-Key`` header; granted every
  permission by definition (deliberate MVP-001b decision).
"""

from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Union

from fastapi import Depends, HTTPException, Request, status
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.core.config import Settings, get_settings
from app.core.db import get_session
from app.core.security import (
    INTERNAL_KEY_HEADER,
    hash_token,
    verify_internal_key,
)
from app.models.identity import Role, Session, User


@dataclass(frozen=True)
class ServicePrincipal:
    """Trusted internal service; full access (documented MVP-001b decision)."""

    name: str = "internal-service"


@dataclass(frozen=True)
class UserPrincipal:
    """Authenticated human with an active session row."""

    user: User
    session: Session


Principal = Union[ServicePrincipal, UserPrincipal]

BEARER_PREFIX = "bearer "


def _unauthorized(detail: str) -> HTTPException:
    return HTTPException(
        status_code=status.HTTP_401_UNAUTHORIZED,
        detail=detail,
        headers={"WWW-Authenticate": "Bearer"},
    )


async def _resolve_user_session(
    db: AsyncSession, token: str
) -> tuple[Session, User]:
    """Validate the raw bearer token against the sessions table.

    Expiry/revocation is filtered in SQL so the comparison runs inside the
    database (portable across PostgreSQL timestamptz and SQLite's naive
    datetimes).
    """
    token_hash = hash_token(token)
    now = datetime.now(timezone.utc)
    row = (
        await db.execute(
            select(Session).where(
                Session.token_hash == token_hash,
                Session.revoked_at.is_(None),
                Session.expires_at > now,
            )
        )
    ).scalar_one_or_none()
    if row is None:
        raise _unauthorized("Invalid or expired session token")
    user = (
        await db.execute(
            select(User)
            .where(User.id == row.user_id)
            .options(selectinload(User.roles).selectinload(Role.permissions))
        )
    ).scalar_one_or_none()
    if user is None or user.status != "active":
        raise _unauthorized("Invalid or expired session token")
    return row, user


async def get_principal(
    request: Request,
    db: AsyncSession = Depends(get_session),
    settings: Settings = Depends(get_settings),
) -> Principal:
    """Resolve the request principal: Bearer session first, then service key.

    A malformed/invalid Bearer token fails the request outright — it never
    falls through to the internal key. The same holds when an
    ``Authorization`` header is present with a scheme other than ``Bearer``
    (review MVP-002a): 401 immediately, no internal-key fallback.
    """
    auth_header = request.headers.get("Authorization", "")
    if auth_header:
        if not auth_header.lower().startswith(BEARER_PREFIX):
            raise _unauthorized(
                "Invalid Authorization scheme: expected 'Bearer <token>'"
            )
        token = auth_header[len(BEARER_PREFIX):].strip()
        if not token:
            raise _unauthorized("Invalid or expired session token")
        session_row, user = await _resolve_user_session(db, token)
        return UserPrincipal(user=user, session=session_row)

    if request.headers.get(INTERNAL_KEY_HEADER):
        verify_internal_key(request, settings)
        return ServicePrincipal()

    raise _unauthorized(
        "Authentication required: Bearer token or X-Internal-Key header"
    )


def user_permissions(principal: UserPrincipal) -> set[str]:
    """Union of permission codes across the user's roles."""
    return {
        permission.code
        for role in principal.user.roles
        for permission in role.permissions
    }


def require_permission(code: str):
    """Dependency factory: allow service principals, check RBAC for users."""

    async def _dependency(principal: Principal = Depends(get_principal)) -> Principal:
        if isinstance(principal, ServicePrincipal):
            return principal  # trusted service: full access
        allowed = user_permissions(principal)
        if code not in allowed:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail=f"Permission required: {code}",
            )
        return principal

    return _dependency
