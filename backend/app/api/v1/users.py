"""User management endpoints (identity module)."""

from datetime import datetime, timezone
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy import delete, func, or_, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload
from starlette.concurrency import run_in_threadpool

from app.core.auth import Principal, ServicePrincipal, get_principal, require_permission
from app.core.db import get_session
from app.core.security import hash_password
from app.models.audience import Intent, UserIntent
from app.models.registration import (
    VERIFICATION_STATUSES,
    RegistrationVerification,
)
from app.models.crm import Team, TeamMembership
from app.models.identity import (
    Interest,
    Role,
    Session,
    TelegramAccount,
    User,
    UserInterest,
    UserRole,
)
from app.schemas.admin import (
    AdminUserFullOut,
    ConsentMini,
    RoleAssignIn,
    UserIntentMini,
    UserMwrRefIn,
    UserMwrRefOut,
    UserTeamEntry,
    UserListItem,
    UserListOut,
)
from app.schemas.identity import UserCreate, UserOut, UserStatusIn, UserStatusOut
from app.services.access import (
    ensure_user_profile_access,
    visible_user_ids,
)
from app.services.consents import current_consents
from app.services.registration import build_registration_summary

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
        mwr_ref_url=user.mwr_ref_url,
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
    "/users",
    response_model=UserListOut,
    dependencies=[Depends(require_permission("users:read"))],
)
async def list_users(
    principal: Principal = Depends(get_principal),
    session: AsyncSession = Depends(get_session),
    limit: int = Query(50, ge=1, le=200),
    offset: int = Query(0, ge=0),
    search: str | None = None,
    country_code: str | None = None,
    locale: str | None = None,
    verification_status: str | None = Query(
        None, description="filter by the LATEST registration verification status"
    ),
) -> UserListOut:
    """Scoped user list for the Web Admin (D-018 interim rule).

    owner → all users; team_manager → users of his managed teams only;
    other roles never hold ``users:read``.
    """
    visible = await visible_user_ids(principal, session)
    filters = []
    if visible is not None:
        if not visible:
            return UserListOut(total=0, items=[])
        filters.append(User.id.in_(visible))
    if search:
        pattern = f"%{search}%"
        filters.append(
            or_(
                User.email.ilike(pattern),
                User.display_name.ilike(pattern),
            )
        )
    if country_code:
        filters.append(User.country_code == country_code.upper())
    if locale:
        filters.append(User.locale == locale)
    if verification_status:
        if verification_status not in VERIFICATION_STATUSES:
            raise HTTPException(
                status.HTTP_422_UNPROCESSABLE_CONTENT,
                detail=f"verification_status must be one of: "
                       f"{', '.join(VERIFICATION_STATUSES)}",
            )
        # Latest record per user; max(id) is the accepted approximation
        # of the canonical (created_at, id) order (append-only history).
        latest_ids = select(func.max(RegistrationVerification.id)).group_by(
            RegistrationVerification.user_id
        )
        matching = (
            select(RegistrationVerification.user_id).where(
                RegistrationVerification.id.in_(latest_ids),
                RegistrationVerification.status == verification_status,
            )
        )
        filters.append(User.id.in_(matching.scalar_subquery()))

    total = await session.scalar(
        select(func.count()).select_from(User).where(*filters)
    )
    rows = await session.execute(
        select(User)
        .options(
            selectinload(User.telegram_accounts),
            selectinload(User.roles),
        )
        .where(*filters)
        .order_by(User.id.desc())
        .limit(limit)
        .offset(offset)
    )
    # Current team memberships for the «Команда» column (D-039): one
    # grouped query for the whole page of users.
    user_rows = rows.scalars().all()
    user_ids = [u.id for u in user_rows]
    team_map: dict[int, list[UserTeamEntry]] = {}
    if user_ids:
        member_rows = (
            await session.execute(
                select(TeamMembership.user_id, Team.id, Team.name, TeamMembership.team_role)
                .join(Team, Team.id == TeamMembership.team_id)
                .where(TeamMembership.user_id.in_(user_ids))
                .order_by(Team.name)
            )
        ).all()
        for uid, tid, name, team_role in member_rows:
            team_map.setdefault(uid, []).append(
                UserTeamEntry(team_id=tid, name=name, team_role=team_role)
            )
    items = []
    for u in user_rows:
        item = UserListItem(
            id=u.id,
            mwr_ref_url=u.mwr_ref_url,
            email=u.email,
            telegram_username=next(
                (
                    acc.username
                    for acc in u.telegram_accounts
                    if acc.username is not None
                ),
                None,
            ),
            roles=[r.code for r in u.roles],
            display_name=u.display_name,
            locale=u.locale,
            country_code=u.country_code,
            status=u.status,
            created_at=u.created_at,
            teams=team_map.get(u.id, []),
        )
        items.append(item)
    return UserListOut(total=total or 0, items=items)


@router.patch(
    "/users/{user_id}/mwr-ref-url",
    response_model=UserMwrRefOut,
    dependencies=[Depends(require_permission("users:write"))],
)
async def set_user_mwr_ref_url(
    user_id: int,
    payload: UserMwrRefIn,
    principal: Principal = Depends(get_principal),
    session: AsyncSession = Depends(get_session),
) -> UserMwrRefOut:
    """Set/clear the user's personal MWR Life referral URL (D-044). The
    URL makes the «MWR Life» attribution mention clickable in delivered
    Telegram posts and expands the [[MWR]] token in article bodies.
    Referral credit follows the author — no cross-user fallback."""
    await ensure_user_profile_access(principal, session, user_id)
    url = (payload.url or "").strip() or None
    if url is not None:
        if len(url) > 500 or not url.lower().startswith(("http://", "https://")):
            raise HTTPException(
                status.HTTP_422_UNPROCESSABLE_CONTENT,
                detail="url must be an http(s) link (max 500 chars) or null",
            )
    user = await session.get(User, user_id)
    if user is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail="User not found"
        )
    user.mwr_ref_url = url
    await session.commit()
    return UserMwrRefOut(user_id=user_id, mwr_ref_url=url)


@router.get(
    "/users/{user_id}",
    response_model=UserOut,
    dependencies=[Depends(require_permission("users:read"))],
)
async def get_user(
    user_id: int,
    principal: Principal = Depends(get_principal),
    session: AsyncSession = Depends(get_session),
) -> UserOut:
    """User profile; D-018 interim scoping — team_manager sees profiles of
    his managed teams only (see ensure_user_profile_access)."""
    user = await _get_user(session, user_id)
    if user is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail="User not found"
        )
    await ensure_user_profile_access(principal, session, user_id)
    return await _user_to_out(user)


@router.get(
    "/users/{user_id}/full",
    response_model=AdminUserFullOut,
    dependencies=[Depends(require_permission("users:read"))],
)
async def get_user_full(
    user_id: int,
    principal: Principal = Depends(get_principal),
    session: AsyncSession = Depends(get_session),
) -> AdminUserFullOut:
    """Aggregated user card: profile + intents + registration summary +
    consents (Web Admin CRM view)."""
    user = await _get_user(session, user_id)
    if user is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail="User not found"
        )
    await ensure_user_profile_access(principal, session, user_id)

    intent_rows = await session.execute(
        select(UserIntent, Intent)
        .join(Intent, UserIntent.intent_id == Intent.id)
        .where(UserIntent.user_id == user_id)
        .order_by(UserIntent.created_at, UserIntent.id)
    )
    intents = [
        UserIntentMini(
            code=intent.code,
            name_en=intent.name_en,
            name_ru=intent.name_ru,
            source=ui.source,
            confidence=ui.confidence,
            created_at=ui.created_at,
        )
        for ui, intent in intent_rows.all()
    ]
    registration = await build_registration_summary(session, user_id)
    consents = await current_consents(session, user_id)
    consents_mini = [
        ConsentMini(
            consent_type_code=code,
            granted=state.granted,
            changed_at=state.changed_at,
        )
        for code, state in sorted(consents.items())
    ]
    profile = (await _user_to_out(user)).model_dump(mode="json")
    return AdminUserFullOut(
        profile=profile,
        roles=[role.code for role in user.roles],
        intents=intents,
        registration=registration,
        consents=consents_mini,
    )


@router.post(
    "/users/{user_id}/roles",
    status_code=status.HTTP_201_CREATED,
    dependencies=[Depends(require_permission("roles:assign"))],
)
async def assign_role(
    user_id: int,
    payload: RoleAssignIn,
    session: AsyncSession = Depends(get_session),
) -> dict:
    user = await _get_user(session, user_id)
    if user is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail="User not found"
        )
    role = (
        await session.execute(select(Role).where(Role.code == payload.role_code))
    ).scalar_one_or_none()
    if role is None:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail=f"Unknown role code: {payload.role_code}",
        )
    duplicate = await session.execute(
        select(UserRole).where(
            UserRole.user_id == user_id, UserRole.role_id == role.id
        )
    )
    if duplicate.scalar_one_or_none() is not None:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="User already has this role",
        )
    session.add(UserRole(user_id=user_id, role_id=role.id))
    await session.commit()
    return {"user_id": user_id, "roles": [r.code for r in user.roles] + [role.code]}


@router.delete(
    "/users/{user_id}/roles/{role_code}",
    dependencies=[Depends(require_permission("roles:assign"))],
)
async def revoke_role(
    user_id: int,
    role_code: str,
    principal: Principal = Depends(get_principal),
    session: AsyncSession = Depends(get_session),
) -> dict:
    if (
        not isinstance(principal, ServicePrincipal)
        and principal.user.id == user_id
        and role_code == "owner"
    ):
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail="cannot remove own owner role",
        )
    user = await _get_user(session, user_id)
    if user is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail="User not found"
        )
    role = (
        await session.execute(select(Role).where(Role.code == role_code))
    ).scalar_one_or_none()
    if role is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail="Role not found"
        )
    pair = await session.execute(
        select(UserRole).where(
            UserRole.user_id == user_id, UserRole.role_id == role.id
        )
    )
    if pair.scalar_one_or_none() is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Role not assigned to user",
        )
    await session.execute(
        delete(UserRole).where(
            UserRole.user_id == user_id, UserRole.role_id == role.id
        )
    )
    await session.commit()
    remaining = [r.code for r in user.roles if r.code != role_code]
    return {"user_id": user_id, "roles": remaining}


@router.patch(
    "/users/{user_id}/status",
    response_model=UserStatusOut,
    dependencies=[Depends(require_permission("users:write"))],
)
async def set_user_status(
    user_id: int,
    payload: UserStatusIn,
    principal: Principal = Depends(get_principal),
    session: AsyncSession = Depends(get_session),
) -> UserStatusOut:
    """Account status: active / blocked / archived (D-030, owner decision
    2026-12-01). A non-active account fails login (auth.py), Mini App auth
    (services/miniapp.py) and session resolution (core/auth.py) on the
    next request; leaving ``active`` also revokes the live sessions here,
    so a token issued before the block never becomes valid again.

    Guards: nobody can block or archive his own account (lockout — same
    convention as the own-owner-role guard in revoke_role); a non-owner
    holding ``users:write`` is limited to the D-018 profile scope.
    """
    if (
        not isinstance(principal, ServicePrincipal)
        and principal.user.id == user_id
        and payload.status != "active"
    ):
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail="cannot block or archive own account",
        )
    await ensure_user_profile_access(principal, session, user_id)
    user = await _get_user(session, user_id)
    if user is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail="User not found"
        )
    user.status = payload.status
    if payload.status != "active":
        # End the account's live sessions for good (gate review D-030):
        # resolution only checks the current status, so a token issued
        # before the block would become valid again once the status
        # returns to active.
        await session.execute(
            update(Session)
            .where(Session.user_id == user_id, Session.revoked_at.is_(None))
            .values(revoked_at=datetime.now(timezone.utc))
            .execution_options(synchronize_session=False)
        )
    await session.commit()
    return UserStatusOut(user_id=user_id, status=payload.status)
