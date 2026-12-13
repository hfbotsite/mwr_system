"""Lead endpoints (CRM module, MVP-002).

Business rules (LEAD_MANAGEMENT.md; BUSINESS_REQUIREMENTS §4, ТЗ §4.8):

* Personal leads belong to a specific partner — ``assigned_user_id`` is
  mandatory at creation and they are never reassigned through this API.
* Central leads start in the shared pool (no assignee) and are distributed
  manually in MVP-002 (automated rules are a future task,
  LEAD_DISTRIBUTION.md).
* Assignees must hold the partner, sales_manager or owner role (D-072). A team_manager may
  assign only to members of his own teams; the project owner may assign to
  anyone.
"""

from datetime import datetime, timezone
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy import delete, func, or_, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.auth import (
    Principal, ServicePrincipal, require_permission,
    user_permissions,
)
from app.core.db import get_session
from app.models.crm import FunnelStage, Lead, UserFunnelStageHistory
from app.models.audience import Intent, UserIntent
from app.models.geo import Country
from app.bot.survey import answers_ru
from app.models.identity import BotSurvey, TelegramAccount, User
from app.models.registration import Consultation
from app.models.marketing import TouchEvent
from app.schemas.crm import LeadAssign, LeadBulkDelete, LeadCreate, LeadOut, LeadType
from app.schemas.registration import SurveyAnswerOut
from app.services.names import resolve_user_names, resolve_user_teams
from app.services.access import (
    lead_scope_conditions,
    managed_member_user_ids,
    managed_team_ids,
    user_role_codes,
)

router = APIRouter()

PERSONAL_NO_ASSIGNEE_DETAIL = (
    "personal leads require assigned_user_id (TZ 4.8)"
)
PERSONAL_REASSIGN_DETAIL = (
    "personal leads are not reassigned (TZ 4.8)"
)
ASSIGNEE_ROLE_DETAIL = (
    "assigned_user_id must have the partner, sales_manager or owner role"
)
ASSIGNEE_SCOPE_DETAIL = (
    "Assignee must be a member of your teams"
)
UNKNOWN_USER_DETAIL = "user_id does not exist"
ASSIGNEE_ROLES = ("partner", "sales_manager", "owner")


async def _validate_assignee(session: AsyncSession, user_id: int) -> None:
    """Assignee must be an existing user with partner, sales_manager or
    owner role (D-072: the project owner may hold leads too)."""
    user = await session.get(User, user_id)
    if user is None:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail=UNKNOWN_USER_DETAIL,
        )
    roles = {role.code for role in user.roles}
    if not set(ASSIGNEE_ROLES) & roles:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail=ASSIGNEE_ROLE_DETAIL,
        )


@router.post(
    "/leads",
    response_model=LeadOut,
    status_code=status.HTTP_201_CREATED,
)
async def create_lead(
    payload: LeadCreate,
    principal: Principal = Depends(require_permission("leads:create")),
    session: AsyncSession = Depends(get_session),
) -> Lead:
    if payload.type == "personal" and payload.assigned_user_id is None:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail=PERSONAL_NO_ASSIGNEE_DETAIL,
        )
    if payload.user_id is not None and await session.get(User, payload.user_id) is None:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail=UNKNOWN_USER_DETAIL,
        )
    if payload.assigned_user_id is not None:
        await _validate_assignee(session, payload.assigned_user_id)

    created_by = (
        None if isinstance(principal, ServicePrincipal) else principal.user.id
    )
    lead = Lead(
        type=payload.type,
        user_id=payload.user_id,
        assigned_user_id=payload.assigned_user_id,
        created_by=created_by,
    )
    session.add(lead)
    try:
        await session.commit()
    except IntegrityError as exc:
        await session.rollback()
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Lead violates a database constraint",
        ) from exc
    await session.refresh(lead)
    return lead


@router.get("/leads", response_model=list[LeadOut])
async def list_leads(
    type: Optional[LeadType] = None,
    principal: Principal = Depends(require_permission("leads:read")),
    session: AsyncSession = Depends(get_session),
) -> list[LeadOut]:
    conditions = await lead_scope_conditions(principal, session)
    stmt = select(Lead).order_by(Lead.id)
    if conditions is not None:
        # OR (review MVP-002a): a mixed-role principal (e.g. team_manager +
        # partner) sees leads matching ANY of its role conditions.
        stmt = stmt.where(or_(*conditions))
    if type is not None:
        stmt = stmt.where(Lead.type == type)
    rows = (await session.execute(stmt)).scalars().all()
    # Readability (D-041): resolved names + the assignee's team names.
    # Email step only for users:read holders (D-040 «без ПД»).
    can_see_email = not isinstance(principal, ServicePrincipal) and (
        "users:read" in user_permissions(principal)
    )
    involved = [
        uid
        for lead in rows
        for uid in (lead.user_id, lead.assigned_user_id)
        if uid is not None
    ]
    names = await resolve_user_names(session, involved, can_see_email)
    team_map = await resolve_user_teams(
        session, [lead.assigned_user_id for lead in rows if lead.assigned_user_id]
    )
    # Funnel stage (D-042, B7): the latest customer-funnel record per
    # linked user (append-only history → max(id) is current).
    lead_user_ids = sorted({lead.user_id for lead in rows if lead.user_id})
    stage_map: dict[int, tuple[str, Optional[str]]] = {}
    if lead_user_ids:
        latest_ids = (
            select(func.max(UserFunnelStageHistory.id))
            # funnel_type INSIDE the subquery: the latest record of OTHER
            # funnels must not displace the user's latest customer record
            # (review P1 — customer→partner is a core product flow).
            .where(UserFunnelStageHistory.funnel_type == "customer")
            .group_by(UserFunnelStageHistory.user_id)
        )
        stage_rows = (
            await session.execute(
                select(
                    UserFunnelStageHistory.user_id,
                    UserFunnelStageHistory.stage_code,
                    FunnelStage.name_ru,
                )
                .outerjoin(
                    FunnelStage,
                    (FunnelStage.funnel_type == UserFunnelStageHistory.funnel_type)
                    & (FunnelStage.code == UserFunnelStageHistory.stage_code),
                )
                .where(
                    UserFunnelStageHistory.id.in_(latest_ids),
                    UserFunnelStageHistory.user_id.in_(lead_user_ids),
                )
            )
        ).all()
        # A code that no longer exists in funnel_stages (D-074 removed
        # stages) is displayed as "stage not set" (D-072), not as a raw
        # code: drop rows where the reference join found no name.
        stage_map = {
            uid: (code, name)
            for uid, code, name in stage_rows
            if name is not None
        }

    # Attribution (D-043 C9): the person's latest touch — source and
    # campaign are denormalized ON the touch row at touch time (D-015),
    # so no share-links join is needed.
    touch_rows = (
        await session.execute(
            select(
                TouchEvent.user_id,
                TouchEvent.source,
                TouchEvent.campaign,
            )
            .where(
                TouchEvent.id.in_(
                    select(func.max(TouchEvent.id))
                    .where(TouchEvent.user_id.in_(lead_user_ids))
                    .group_by(TouchEvent.user_id)
                ),
            )
        )
    ).all() if lead_user_ids else []
    source_map = {uid: (s, c) for uid, s, c in touch_rows}

    # Qualification (D-043 C10): INTERIM criterion of D-036 — any fixed
    # intent qualifies the person; the basis names the intent. The
    # criterion itself remains an open owner question (D-036).
    intent_rows = (
        await session.execute(
            select(
                UserIntent.user_id,
                Intent.name_ru,
                Intent.code,
            )
            .join(Intent, Intent.id == UserIntent.intent_id)
            .where(UserIntent.user_id.in_(lead_user_ids))
            # Deterministic basis while D-036 is open: the FIRST intent by
            # id (earliest fixation) names the qualification.
            .order_by(UserIntent.id)
        )
    ).all() if lead_user_ids else []
    intent_map = {}
    interests_map: dict[int, list[str]] = {}
    for uid, name, code in intent_rows:
        intent_map.setdefault(uid, (name or code))
        label = name or code
        if label not in interests_map.setdefault(uid, []):
            interests_map[uid].append(label)
    # D-066: the answers the person gave to the bot survey (all questions).
    survey_map: dict[int, list[SurveyAnswerOut]] = {}
    if lead_user_ids:
        for uid, answers in (
            await session.execute(
                select(BotSurvey.user_id, BotSurvey.answers).where(
                    BotSurvey.user_id.in_(lead_user_ids)
                )
            )
        ).all():
            survey_map[uid] = [
                SurveyAnswerOut(question=question, answer=answer)
                for question, answer in answers_ru(answers or {})
            ]
    # D-068/D-069: whose subscription Telegram confirmed.
    channel_subscribed: set[int] = set()
    if lead_user_ids:
        channel_subscribed = set(
            (
                await session.execute(
                    select(BotSurvey.user_id).where(
                        BotSurvey.user_id.in_(lead_user_ids),
                        BotSurvey.channel_subscribed_at.is_not(None),
                    )
                )
            ).scalars().all()
        )
    # D-075: the language and the country of the person (the country name
    # in Russian); the country comes from the bot onboarding (D-075) and
    # feeds the Geo analytics.
    profile_map: dict[int, tuple[Optional[str], Optional[str]]] = {}
    if lead_user_ids:
        profile_rows = (
            await session.execute(
                select(User.id, User.locale, User.country_code).where(
                    User.id.in_(lead_user_ids)
                )
            )
        ).all()
        codes = {country for _, _, country in profile_rows if country}
        country_names: dict[str, str] = {}
        if codes:
            country_names = dict(
                (
                    await session.execute(
                        select(Country.code, Country.name_ru).where(
                            Country.code.in_(codes)
                        )
                    )
                ).all()
            )
        profile_map = {
            uid: (locale, country_names.get(country) if country else None)
            for uid, locale, country in profile_rows
        }
    # D-057: the person's contact line (Telegram handle, email) — personal
    # data, resolved only for users:read holders.
    contacts: dict[int, dict[str, Optional[str]]] = {}
    if can_see_email and lead_user_ids:
        accounts = (
            await session.execute(
                select(TelegramAccount.user_id, TelegramAccount.username).where(
                    TelegramAccount.user_id.in_(lead_user_ids),
                    TelegramAccount.username.is_not(None),
                    TelegramAccount.is_primary.is_(True),
                )
            )
        ).all()
        for uid, username in accounts:
            contacts.setdefault(uid, {})["telegram_username"] = username
        mails = (
            await session.execute(
                select(User.id, User.email).where(
                    User.id.in_(lead_user_ids), User.email.is_not(None)
                )
            )
        ).all()
        for uid, email in mails:
            contacts.setdefault(uid, {})["email"] = email
    # D-052: a consultation request that is still open marks the lead.
    open_consultations = set(
        (
            await session.execute(
                select(Consultation.user_id).where(
                    Consultation.status == "new",
                    Consultation.user_id.in_(lead_user_ids),
                )
            )
        ).scalars()
    ) if lead_user_ids else set()
    return [
        LeadOut(
            id=lead.id,
            type=lead.type,
            user_id=lead.user_id,
            assigned_user_id=lead.assigned_user_id,
            assigned_at=lead.assigned_at,
            created_by=lead.created_by,
            created_at=lead.created_at,
            updated_at=lead.updated_at,
            user_name=names.get(lead.user_id) if lead.user_id else None,
            user_locale=(
                profile_map[lead.user_id][0] if lead.user_id in profile_map else None
            ),
            user_country_name=(
                profile_map[lead.user_id][1] if lead.user_id in profile_map else None
            ),
            assigned_user_name=(
                names.get(lead.assigned_user_id) if lead.assigned_user_id else None
            ),
            assigned_user_teams=[
                name for _, name in team_map.get(lead.assigned_user_id, [])
            ],
            stage_code=(
                stage_map[lead.user_id][0]
                if lead.user_id in stage_map
                else None
            ),
            stage_name_ru=(
                stage_map[lead.user_id][1]
                if lead.user_id in stage_map
                else None
            ),
            interests=interests_map.get(lead.user_id, []),
            telegram_username=(contacts.get(lead.user_id, {}).get("telegram_username")
                              if lead.user_id else None),
            email=(contacts.get(lead.user_id, {}).get("email")
                   if lead.user_id else None),
            consultation_open=lead.user_id in open_consultations,
            survey=survey_map.get(lead.user_id, []) if lead.user_id else [],
            channel_subscribed=(lead.user_id in channel_subscribed) if lead.user_id else False,
            source=(
                source_map[lead.user_id][0]
                if lead.user_id in source_map
                else None
            ),
            source_campaign=(
                source_map[lead.user_id][1]
                if lead.user_id in source_map
                else None
            ),
            qualified=lead.user_id in intent_map,
            qualification_basis=(
                f"интент: {intent_map[lead.user_id]}"
                if lead.user_id in intent_map
                else None
            ),
        )
        for lead in rows
    ]


@router.post("/leads/{lead_id}/to-pool", response_model=LeadOut)
async def return_lead_to_pool(
    lead_id: int,
    principal: Principal = Depends(require_permission("leads:assign")),
    session: AsyncSession = Depends(get_session),
) -> Lead:
    """Return a personal lead to the central pool (D-042, owner request):
    type personal → central, the assignment (user + timestamp) is cleared.
    The inverse of assign; requires leads:assign. Scope (invariant 9,
    review P2): a non-owner TM may return only leads whose current
    assignee is in his managed teams (or himself). The Lead row is a
    current-state record — updated_at records WHEN the flip happened, not
    who; no separate lead history table exists."""
    lead = await session.get(Lead, lead_id)
    if lead is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail="Lead not found"
        )
    if lead.type != "personal":
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail="only personal leads can be returned to the pool",
        )
    if not isinstance(principal, ServicePrincipal) and (
        "owner" not in user_role_codes(principal)
    ):
        # TM (the only other role with leads:assign): restricted to leads
        # assigned within his own teams (or to himself) — the mirror of
        # the assign restriction.
        team_ids = await managed_team_ids(session, principal.user.id)
        members = await managed_member_user_ids(session, team_ids)
        members.add(principal.user.id)
        if lead.assigned_user_id not in members:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Lead is outside your teams scope",
            )
    lead.type = "central"
    lead.assigned_user_id = None
    lead.assigned_at = None
    await session.commit()
    await session.refresh(lead)
    return lead


@router.post("/leads/{lead_id}/assign", response_model=LeadOut)
async def assign_lead(
    lead_id: int,
    payload: LeadAssign,
    principal: Principal = Depends(require_permission("leads:assign")),
    session: AsyncSession = Depends(get_session),
) -> Lead:
    lead = await session.get(Lead, lead_id)
    if lead is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail="Lead not found"
        )
    if lead.type != "central":
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail=PERSONAL_REASSIGN_DETAIL,
        )
    await _validate_assignee(session, payload.user_id)

    if not isinstance(principal, ServicePrincipal) and (
        "owner" not in user_role_codes(principal)
    ):
        # team_manager (the only other role with leads:assign): restricted
        # to members of his own teams.
        team_ids = await managed_team_ids(session, principal.user.id)
        members = await managed_member_user_ids(session, team_ids)
        if payload.user_id not in members:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                detail=ASSIGNEE_SCOPE_DETAIL,
            )

    lead.assigned_user_id = payload.user_id
    lead.assigned_at = datetime.now(timezone.utc)
    await session.commit()
    await session.refresh(lead)
    return lead


@router.delete("/leads/{lead_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_lead(
    lead_id: int,
    principal: Principal = Depends(require_permission("leads:delete")),
    session: AsyncSession = Depends(get_session),
) -> None:
    """Delete a lead (D-071, owner request): the Lead row is removed from
    the database for good. Nothing else is touched — no table references
    ``leads``; the person's own data (survey answers, consultations, funnel
    history) belongs to the user, not to the lead. A person who shows a new
    interest in the bot gets a lead again (the bot creates one).

    Scope: only the leads the caller sees in the list (``lead_scope_conditions``)
    — the owner any lead, a team_manager the leads of his teams. A lead
    outside the scope answers 404, as a missing one. Signed-in users only:
    a service key cannot delete leads.
    """
    if isinstance(principal, ServicePrincipal):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Lead deletion is allowed for signed-in users only",
        )
    if not await _scoped_lead_ids(principal, session, [lead_id]):
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail="Lead not found"
        )
    await session.execute(delete(Lead).where(Lead.id == lead_id))
    await session.commit()


async def _scoped_lead_ids(
    principal: Principal, session: AsyncSession, lead_ids: list[int]
) -> list[int]:
    """Ids among ``lead_ids`` the caller may act on (the list scope)."""
    stmt = select(Lead.id).where(Lead.id.in_(lead_ids))
    conditions = await lead_scope_conditions(principal, session)
    if conditions is not None:
        stmt = stmt.where(or_(*conditions))
    return list((await session.execute(stmt)).scalars().all())


@router.post("/leads/bulk-delete")
async def bulk_delete_leads(
    payload: LeadBulkDelete,
    principal: Principal = Depends(require_permission("leads:delete")),
    session: AsyncSession = Depends(get_session),
) -> dict[str, int]:
    """Delete the selected leads in one action (D-073, owner request). Same
    rule as the single deletion: only the leads inside the caller's scope are
    removed; the others are counted as ``missing``. One transaction."""
    if isinstance(principal, ServicePrincipal):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Lead deletion is allowed for signed-in users only",
        )
    ids = sorted(set(payload.ids))
    found = await _scoped_lead_ids(principal, session, ids)
    if found:
        await session.execute(delete(Lead).where(Lead.id.in_(found)))
        await session.commit()
    return {"deleted": len(found), "missing": len(ids) - len(found)}
