"""Telegram Mini App endpoints (MVP-006).

* ``POST /miniapp/auth`` — public; the raw Telegram ``initData`` is
  verified SERVER-side (HMAC signature + auth_date freshness, AGENTS.md
  invariant) and exchanged for a normal bearer session. An empty
  ``settings.bot_token`` disables the endpoint (503) before any
  signature work. Invalid signature / malformed payload / stale
  auth_date → uniform 401 (no detail differentiation — do not help an
  attacker distinguish tampering from staleness).

* ``/me/*`` — SELF-SERVICE routes, principal-based WITHOUT permissions
  (ROLES_AND_PERMISSIONS.md stays at v4): a user principal always acts
  on THEMSELVES; a foreign ``user_id`` is a 403. The trusted service
  principal (bot) must state the target ``user_id`` explicitly in the
  body / query, otherwise 422 — mirroring how bot scenarios pass
  user_id into services.

* ``GET /users/{user_id}/consents`` — staff reading of the append-only
  consent history behind ``funnel:read`` + row-level ``ensure_user_access``
  (same PII limitation as other personal CRM data).
"""

from typing import Optional

from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.bot.services import CountrySelectionError, set_country
from app.core.auth import (
    Principal,
    ServicePrincipal,
    get_principal,
    require_permission,
)
from app.core.config import Settings, get_settings
from app.core.db import get_session
from app.models.audience import Intent, UserIntent
from app.models.geo import Country
from app.models.identity import User
from app.schemas.miniapp import (
    ConsentCurrentOut,
    ConsentRecordOut,
    ConsentSetIn,
    ConsultationSelfIn,
    CountryRefOut,
    IntentDeclareIn,
    MeIntentOut,
    MePatchIn,
    MePatchOut,
    MiniAppAuthIn,
    MiniAppAuthOut,
    MiniAppUserOut,
    ProfileOut,
    UserConsentsOut,
)
from app.schemas.registration import ConsultationOut, RegistrationSummaryOut
from app.services.access import ensure_user_access, get_user_or_404
from app.services.consents import (
    InvalidConsentSourceError,
    UnknownConsentTypeError,
    current_consents,
    consent_history,
    record_consent,
)
from app.services.intents import InvalidIntentValueError, UnknownIntentError, set_user_intent
from app.services.miniapp import (
    AUTH_DISABLED_DETAIL,
    INVALID_INIT_DATA_DETAIL,
    MiniAppAuthDisabled,
    MiniAppAuthError,
    authenticate,
    request_consultation,
)
from app.services.registration import build_registration_summary

router = APIRouter()

FOREIGN_TARGET_DETAIL = "Self-service routes act on the authenticated user only"
SERVICE_TARGET_REQUIRED_DETAIL = (
    "user_id is required for service principals on self-service routes"
)
UNKNOWN_COUNTRY_DETAIL = "Unknown country code"
DISABLED_COUNTRY_DETAIL = "Country is disabled for selection"

# Consent source for self-service writes: the Mini App user records
# 'mini_app'; the trusted bot service principal records 'bot' (same
# vocabulary as consents.source).
SELF_CONSENT_SOURCE = "mini_app"
SERVICE_CONSENT_SOURCE = "bot"


async def resolve_self_target(
    principal: Principal,
    session: AsyncSession,
    target_user_id: Optional[int],
) -> int:
    """The only user a self-service route may act on (server-side check).

    Human principal: always themselves; an explicit non-matching
    ``user_id`` is refused with 403 (it never resolves the foreign user,
    so no existence leak). Service principal: ``user_id`` is REQUIRED
    (422) and must exist (404).
    """
    if isinstance(principal, ServicePrincipal):
        if target_user_id is None:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                detail=SERVICE_TARGET_REQUIRED_DETAIL,
            )
        await get_user_or_404(session, target_user_id)
        return target_user_id
    me = principal.user.id
    if target_user_id is not None and target_user_id != me:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN, detail=FOREIGN_TARGET_DETAIL
        )
    return me


async def _me_intents(session: AsyncSession, user_id: int) -> list[MeIntentOut]:
    rows = await session.execute(
        select(UserIntent, Intent)
        .join(Intent, Intent.id == UserIntent.intent_id)
        .where(UserIntent.user_id == user_id)
        .order_by(UserIntent.created_at, UserIntent.id)
    )
    return [
        MeIntentOut(
            intent_code=intent.code,
            name_en=intent.name_en,
            name_ru=intent.name_ru,
            source=row.source,
            created_at=row.created_at,
        )
        for row, intent in rows.all()
    ]


async def _me_consents(
    session: AsyncSession, user_id: int
) -> dict[str, ConsentCurrentOut]:
    current = await current_consents(session, user_id)
    return {
        code: ConsentCurrentOut(granted=item.granted, changed_at=item.changed_at)
        for code, item in current.items()
    }


# --- initData auth (public) --------------------------------------------------


@router.post("/miniapp/auth", response_model=MiniAppAuthOut)
async def miniapp_auth(
    payload: MiniAppAuthIn,
    session: AsyncSession = Depends(get_session),
    settings: Settings = Depends(get_settings),
) -> MiniAppAuthOut:
    try:
        result = await authenticate(session, payload.init_data, settings)
    except MiniAppAuthDisabled as exc:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail=AUTH_DISABLED_DETAIL,
        ) from exc
    except MiniAppAuthError as exc:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail=INVALID_INIT_DATA_DETAIL,
            headers={"WWW-Authenticate": "Bearer"},
        ) from exc
    user = result.user
    return MiniAppAuthOut(
        access_token=result.access_token,
        expires_at=result.expires_at,
        user=MiniAppUserOut(
            id=user.id,
            display_name=user.display_name,
            locale=user.locale,
            country_code=user.country_code,
        ),
    )


# --- Self-service /me/* (principal-based, no permissions) --------------------


async def _get_me_or_404(session: AsyncSession, user_id: int) -> User:
    user = await session.get(User, user_id)
    if user is None:  # pragma: no cover — resolve_self_target checked 404
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail="User not found"
        )
    return user


@router.get("/me/profile", response_model=ProfileOut)
async def my_profile(
    user_id: Optional[int] = Query(default=None),
    principal: Principal = Depends(get_principal),
    session: AsyncSession = Depends(get_session),
) -> ProfileOut:
    target_id = await resolve_self_target(principal, session, user_id)
    user = await _get_me_or_404(session, target_id)
    return ProfileOut(
        id=user.id,
        locale=user.locale,
        country_code=user.country_code,
        intents=await _me_intents(session, target_id),
        consents=await _me_consents(session, target_id),
        registration_summary=await build_registration_summary(session, target_id),
    )


@router.patch("/me", response_model=MePatchOut)
async def patch_me(
    payload: MePatchIn,
    principal: Principal = Depends(get_principal),
    session: AsyncSession = Depends(get_session),
) -> MePatchOut:
    target_id = await resolve_self_target(principal, session, payload.user_id)
    user = await _get_me_or_404(session, target_id)

    if payload.country_code is not None:
        # One place for the D-004 rules (reference + not disabled): the bot's
        # set_country. It commits; a refusal maps to the bot-analogue 422.
        try:
            await set_country(session, target_id, payload.country_code)
        except CountrySelectionError as exc:
            detail = (
                DISABLED_COUNTRY_DETAIL
                if exc.reason == "disabled"
                else UNKNOWN_COUNTRY_DETAIL
            )
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_CONTENT, detail=detail
            ) from exc
    if payload.locale is not None:
        user.locale = payload.locale
    await session.commit()
    await session.refresh(user)
    return MePatchOut(
        id=user.id, locale=user.locale, country_code=user.country_code
    )


@router.get("/me/intents", response_model=list[MeIntentOut])
async def my_intents(
    user_id: Optional[int] = Query(default=None),
    principal: Principal = Depends(get_principal),
    session: AsyncSession = Depends(get_session),
) -> list[MeIntentOut]:
    target_id = await resolve_self_target(principal, session, user_id)
    return await _me_intents(session, target_id)


@router.post(
    "/me/intents",
    response_model=MeIntentOut,
    status_code=status.HTTP_201_CREATED,
)
async def declare_intent(
    payload: IntentDeclareIn,
    principal: Principal = Depends(get_principal),
    session: AsyncSession = Depends(get_session),
) -> MeIntentOut:
    """Self-declaration from the Mini App: the same explicit user choice as
    a bot menu press, recorded with source='mini_app' (INTENT_DETECTION.md)."""
    target_id = await resolve_self_target(principal, session, payload.user_id)
    try:
        row = await set_user_intent(
            session, target_id, payload.intent_code, source="mini_app"
        )
    except UnknownIntentError as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail="Unknown intent code",
        ) from exc
    except InvalidIntentValueError as exc:  # pragma: no cover — fixed source
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail="Invalid intent source",
        ) from exc
    intent = await session.get(Intent, row.intent_id)
    return MeIntentOut(
        intent_code=intent.code,
        name_en=intent.name_en,
        name_ru=intent.name_ru,
        source=row.source,
        created_at=row.created_at,
    )


@router.get("/me/registration", response_model=RegistrationSummaryOut)
async def my_registration_summary(
    user_id: Optional[int] = Query(default=None),
    principal: Principal = Depends(get_principal),
    session: AsyncSession = Depends(get_session),
) -> RegistrationSummaryOut:
    target_id = await resolve_self_target(principal, session, user_id)
    return await build_registration_summary(session, target_id)


@router.post(
    "/me/consultations",
    response_model=ConsultationOut,
    status_code=status.HTTP_201_CREATED,
)
async def request_my_consultation(
    payload: ConsultationSelfIn,
    principal: Principal = Depends(get_principal),
    session: AsyncSession = Depends(get_session),
) -> ConsultationOut:
    """Append-only consultation request + pending acknowledgement
    notification (delivered by the bot's outbox poller)."""
    target_id = await resolve_self_target(principal, session, payload.user_id)
    user = await _get_me_or_404(session, target_id)
    consultation, _notification = await request_consultation(
        session, user, payload.summary
    )
    await session.refresh(consultation)
    return consultation


@router.get("/me/consents", response_model=dict[str, ConsentCurrentOut])
async def my_consents(
    user_id: Optional[int] = Query(default=None),
    principal: Principal = Depends(get_principal),
    session: AsyncSession = Depends(get_session),
) -> dict[str, ConsentCurrentOut]:
    """Current consent state per reference type (missing record →
    not granted, changed_at null). Revocation is always possible —
    acceptance scenario ТЗ §7.2-16."""
    target_id = await resolve_self_target(principal, session, user_id)
    return await _me_consents(session, target_id)


@router.post(
    "/me/consents",
    response_model=ConsentRecordOut,
    status_code=status.HTTP_201_CREATED,
)
async def set_my_consent(
    payload: ConsentSetIn,
    principal: Principal = Depends(get_principal),
    session: AsyncSession = Depends(get_session),
) -> ConsentRecordOut:
    """Append one consent fact (grant OR revocation; nothing is ever
    updated or deleted). ``granted=false`` works without a prior grant."""
    target_id = await resolve_self_target(principal, session, payload.user_id)
    source = (
        SERVICE_CONSENT_SOURCE
        if isinstance(principal, ServicePrincipal)
        else SELF_CONSENT_SOURCE
    )
    try:
        row = await record_consent(
            session, target_id, payload.consent_type, payload.granted, source
        )
    except UnknownConsentTypeError as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail="Unknown consent type",
        ) from exc
    except InvalidConsentSourceError as exc:  # pragma: no cover — fixed source
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail="Invalid consent source",
        ) from exc
    return row


@router.get("/me/countries", response_model=list[CountryRefOut])
async def my_country_choices(
    principal: Principal = Depends(get_principal),
    session: AsyncSession = Depends(get_session),
) -> list[CountryRefOut]:
    """Countries the Mini App user may pick: the approved-for-promotion
    subset of the reference (D-004).

    Deliberately NOT staff ``GET /countries`` (``countries:read`` is an
    owner/team_manager permission a platform user does not hold) — this
    is the principal-based self-service variant of the same reference.
    """
    del principal  # any authenticated principal may read the picker list
    rows = await session.execute(
        select(Country)
        .where(Country.promotion_status == "approved_for_promotion")
        .order_by(Country.name_en)
    )
    return [
        CountryRefOut(code=c.code, name_en=c.name_en, name_ru=c.name_ru)
        for c in rows.scalars().all()
    ]


# --- Staff reading (existing permission, matrix unchanged) -------------------


@router.get("/users/{user_id}/consents", response_model=UserConsentsOut)
async def get_user_consents(
    user_id: int,
    principal: Principal = Depends(require_permission("funnel:read")),
    session: AsyncSession = Depends(get_session),
) -> UserConsentsOut:
    await get_user_or_404(session, user_id)
    await ensure_user_access(principal, session, user_id)
    history = await consent_history(session, user_id)
    return UserConsentsOut(
        user_id=user_id,
        consents=await _me_consents(session, user_id),
        history=[
            ConsentRecordOut(
                consent_type_code=row.consent_type_code,
                granted=row.granted,
                source=row.source,
                created_at=row.created_at,
            )
            for row in history
        ],
    )


# Self-service intent removal (ТЗ §4.4 — user correction): the Mini App
# user acts on THEIR OWN intents only, without staff permissions — symmetric
# with POST /me/intents (review MVP-012: funnel:write made the route
# unusable for the target audience).
@router.delete("/me/intents/{intent_code}")
async def delete_own_intent(
    intent_code: str,
    principal: Principal = Depends(get_principal),
    session: AsyncSession = Depends(get_session),
) -> dict:
    """Снятие намерения пользователем (ТЗ §4.4 — user correction). Only self."""
    if isinstance(principal, ServicePrincipal):
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_CONTENT,
            "service principal must pass explicit user_id — use POST /me/intents",
        )
    user_id = principal.user.id
    from app.models.audience import Intent, UserIntent

    intent = (
        await session.execute(select(Intent).where(Intent.code == intent_code))
    ).scalar_one_or_none()
    if intent is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Intent not found")
    row = (
        await session.execute(
            select(UserIntent).where(
                UserIntent.user_id == user_id,
                UserIntent.intent_id == intent.id,
            )
        )
    ).scalar_one_or_none()
    if row is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Intent not set for user")
    await session.delete(row)
    await session.commit()
    return {"removed": intent_code}
