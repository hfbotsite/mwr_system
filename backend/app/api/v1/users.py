"""User management endpoints (identity module)."""

from typing import Optional

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload
from starlette.concurrency import run_in_threadpool

from app.core.auth import require_permission
from app.core.db import get_session
from app.core.security import hash_password
from app.models.identity import (
    Interest,
    Role,
    TelegramAccount,
    User,
    UserInterest,
    UserRole,
)
from app.schemas.identity import UserCreate, UserOut

router = APIRouter()

VALID_INTEREST_SOURCES = ("bot", "mini_app", "admin")


async def _user_to_out(user: User) -> UserOut:
    return UserOut(
        id=user.id,
        email=user.email,
        display_name=user.display_name,
        locale=user.locale,
        status=user.status,
        telegram_accounts=[
            {
                "telegram_user_id": acc.telegram_user_id,
                "username": acc.username,
                "first_name": acc.first_name,
                "last_name": acc.last_name,
                "language_code": acc.language_code,
                "is_primary": acc.is_primary,
                "authenticated_at": acc.authenticated_at,
            }
            for acc in user.telegram_accounts
        ],
        roles=[role.code for role in user.roles],
        interests=[interest.code for interest in user.interests],
    )


async def _get_user(session: AsyncSession, user_id: int) -> Optional[User]:
    result = await session.execute(
        select(User)
        .where(User.id == user_id)
        .options(
            selectinload(User.telegram_accounts),
            selectinload(User.roles),
            selectinload(User.interests),
        )
    )
    return result.scalar_one_or_none()


@router.post(
    "/users",
    response_model=UserOut,
    status_code=status.HTTP_201_CREATED,
    dependencies=[Depends(require_permission("users:write"))],
)
async def create_user(
    payload: UserCreate,
    session: AsyncSession = Depends(get_session),
) -> UserOut:
    # Resolve references first so unknown codes fail with 422 before inserts.
    role_by_code: dict[str, Role] = {}
    if payload.role_codes:
        result = await session.execute(
            select(Role).where(Role.code.in_(payload.role_codes))
        )
        role_by_code = {role.code: role for role in result.scalars()}
        unknown_roles = set(payload.role_codes) - set(role_by_code)
        if unknown_roles:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                detail=f"Unknown role codes: {sorted(unknown_roles)}",
            )

    interest_by_code: dict[str, Interest] = {}
    if payload.interests:
        codes = [item.code for item in payload.interests]
        result = await session.execute(select(Interest).where(Interest.code.in_(codes)))
        interest_by_code = {i.code: i for i in result.scalars()}
        unknown_interests = {item.code for item in payload.interests} - set(
            interest_by_code
        )
        if unknown_interests:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                detail=f"Unknown interest codes: {sorted(unknown_interests)}",
            )
        bad_sources = [
            item.source
            for item in payload.interests
            if item.source not in VALID_INTEREST_SOURCES
        ]
        if bad_sources:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                detail=f"Invalid interest source(s): {sorted(set(bad_sources))}",
            )

    # PBKDF2 (600k iterations) must not block the event loop.
    password_hash = (
        await run_in_threadpool(hash_password, payload.password)
        if payload.password
        else None
    )
    user = User(
        email=str(payload.email) if payload.email else None,
        password_hash=password_hash,
        display_name=payload.display_name,
        locale=payload.locale,
        country_code=payload.country_code,
        status="active",
    )
    session.add(user)
    try:
        await session.flush()
    except IntegrityError as exc:
        await session.rollback()
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="User or linked account violates a uniqueness constraint",
        ) from exc

    if payload.telegram_account is not None:
        ta = payload.telegram_account
        session.add(
            TelegramAccount(
                user_id=user.id,
                telegram_user_id=ta.telegram_user_id,
                username=ta.username,
                first_name=ta.first_name,
                last_name=ta.last_name,
                language_code=ta.language_code,
            )
        )

    for code in dict.fromkeys(payload.role_codes):  # dedupe, keep order
        session.add(UserRole(user_id=user.id, role_id=role_by_code[code].id))

    seen_interests: set[str] = set()
    for item in payload.interests:
        if item.code in seen_interests:
            continue
        seen_interests.add(item.code)
        session.add(
            UserInterest(
                user_id=user.id, interest_id=interest_by_code[item.code].id,
                source=item.source,
            )
        )

    try:
        await session.commit()
    except IntegrityError as exc:
        await session.rollback()
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Linked account violates a uniqueness constraint",
        ) from exc

    loaded = await _get_user(session, user.id)
    if loaded is None:
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="user disappeared after commit",
        )
    return await _user_to_out(loaded)


@router.get(
    "/users/{user_id}",
    response_model=UserOut,
    dependencies=[Depends(require_permission("users:read"))],
)
async def get_user(
    user_id: int,
    session: AsyncSession = Depends(get_session),
) -> UserOut:
    user = await _get_user(session, user_id)
    if user is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail="User not found"
        )
    return await _user_to_out(user)
