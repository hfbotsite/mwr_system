"""Authentication endpoints for human principals (sessions).

* ``POST /auth/login``  — public; email + password -> bearer token.
* ``POST /auth/logout`` — bearer token; revokes the current session.
* ``GET  /auth/me``     — bearer token; profile + roles + permissions.

Services keep using ``X-Internal-Key`` and do not log in.
Telegram initData verification arrives with the Mini App (MVP-006).
"""

from datetime import datetime, timedelta, timezone

from fastapi import APIRouter, Depends, HTTPException, Request, status
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from starlette.concurrency import run_in_threadpool

from app.core.auth import Principal, UserPrincipal, get_principal, user_permissions
from app.core.config import Settings, get_settings
from app.core.db import get_session
from app.core.security import (
    generate_session_token,
    hash_password,
    hash_token,
    verify_password,
)
from app.models.identity import Session, User
from app.schemas.identity import LoginIn, MeOut, TokenOut

router = APIRouter()

LOGIN_FAILED_DETAIL = "Invalid email or password"

# Anti-timing for unknown emails (review MVP-002a): a real PBKDF2
# verification runs against this pre-computed hash so the response time
# does not reveal whether the email exists. Computed once at import.
DUMMY_PASSWORD_HASH = hash_password("dummy-anti-timing-value")


def _unauthorized(detail: str) -> HTTPException:
    return HTTPException(
        status_code=status.HTTP_401_UNAUTHORIZED,
        detail=detail,
        headers={"WWW-Authenticate": "Bearer"},
    )


@router.post("/auth/login", response_model=TokenOut)
async def login(
    payload: LoginIn,
    request: Request,
    db: AsyncSession = Depends(get_session),
    settings: Settings = Depends(get_settings),
) -> TokenOut:
    user = (
        await db.execute(select(User).where(User.email == payload.email))
    ).scalar_one_or_none()
    # Uniform 401 for unknown email / missing password / wrong password /
    # inactive account (no account enumeration).
    if user is None:
        # Anti-timing: run a dummy PBKDF2 verification (off the event loop)
        # so this path takes as long as a real password check.
        await run_in_threadpool(verify_password, payload.password, DUMMY_PASSWORD_HASH)
        raise _unauthorized(LOGIN_FAILED_DETAIL)
    password_ok = user.password_hash and await run_in_threadpool(
        verify_password, payload.password, user.password_hash
    )
    if not password_ok:
        raise _unauthorized(LOGIN_FAILED_DETAIL)
    if user.status != "active":
        raise _unauthorized(LOGIN_FAILED_DETAIL)

    raw_token = generate_session_token()
    expires_at = datetime.now(timezone.utc) + timedelta(days=settings.session_ttl_days)
    user_agent = request.headers.get("user-agent")
    db.add(
        Session(
            user_id=user.id,
            token_hash=hash_token(raw_token),
            expires_at=expires_at,
            user_agent=user_agent[:255] if user_agent else None,
        )
    )
    await db.commit()
    return TokenOut(access_token=raw_token, expires_at=expires_at)


@router.post("/auth/logout")
async def logout(
    principal: Principal = Depends(get_principal),
    db: AsyncSession = Depends(get_session),
) -> dict[str, str]:
    if not isinstance(principal, UserPrincipal):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Logout requires a user session",
        )
    principal.session.revoked_at = datetime.now(timezone.utc)
    db.add(principal.session)
    await db.commit()
    return {"status": "logged out"}


@router.get("/auth/me", response_model=MeOut)
async def me(principal: Principal = Depends(get_principal)) -> MeOut:
    if not isinstance(principal, UserPrincipal):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Profile is only available for user sessions",
        )
    user = principal.user
    return MeOut(
        id=user.id,
        email=user.email,
        display_name=user.display_name,
        roles=[role.code for role in user.roles],
        permissions=sorted(user_permissions(principal)),
    )
