"""Analytics endpoints (MVP-009, ТЗ §4.14 + Performance Feedback §4.11-9).

Permission: ``analytics:read`` (owner / team_manager / analyst — RBAC v7).
Scoping: owner/service → global; team_manager → his teams; analyst →
aggregated global numbers WITHOUT any personal-data detail (D-008/PII rule
extended to analytics); partner → 403.

All metrics are computed from existing tables (no denormalized counters —
REPORTING.md rule: facts, not cached hypotheses).
"""

from datetime import datetime, timedelta, timezone
from typing import Optional

import logging

from fastapi import APIRouter, Depends, Query
from aiogram.client.session.aiohttp import AiohttpSession
from sqlalchemy import func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.auth import Principal, ServicePrincipal, get_principal, require_permission
from app.core.config import get_settings
from app.core.db import get_session
from app.models.content import (
    CampaignExpense,
    ContentPublication,
    ContentItem,
    ContentSource,
    ContentTranslation,
    MediaAsset,
    PublishingChannel,
)
from app.models.crm import FunnelStage, Lead, Team, UserFunnelStageHistory
from app.models.identity import Role, User, UserRole
from app.models.identity import TelegramAccount
from app.models.marketing import ShareLink, TouchEvent
from app.services.content import (
    CHANNEL_CONTENT_TARGETS,
    LEGACY_TOPIC_BUCKET,
    generate_mix_reminders,
)
from app.models.audience import AiResult, Intent, UserIntent
from app.models.registration import Consultation, RegistrationVerification
from app.models.security import Consent
from app.services.access import (
    crm_visible_user_ids,
    managed_team_ids,
    visible_user_ids,
    managed_team_user_ids,
    user_role_codes,
)

router = APIRouter()

logger = logging.getLogger("tgi.analytics")


async def _scope_user_ids(
    principal: Principal, session: AsyncSession
) -> Optional[set[int]]:
    """None = unrestricted (owner/service); set = TM's team users; for
    analyst — None as well (aggregated global numbers, no per-user detail
    is exposed by the analytics endpoints themselves)."""
    if isinstance(principal, ServicePrincipal):
        return None
    roles = user_role_codes(principal)
    if "owner" in roles:
        return None
    if "team_manager" in roles:
        return await managed_team_user_ids(
            session, await managed_team_ids(session, principal.user.id)
        )
    if "analyst" in roles:
        return None
    return set()  # partner/sales_manager/viewer/content_manager see nothing


def _user_filter(user_ids: Optional[set[int]]):
    return User.id.in_(user_ids) if user_ids is not None else None


async def _count(session: AsyncSession, model, *conditions) -> int:
    active = [c for c in conditions if c is not None]
    stmt = select(func.count()).select_from(model)
    if active:
        stmt = stmt.where(*active)
    return (await session.scalar(stmt)) or 0


@router.get("/analytics/overview", dependencies=[Depends(require_permission("analytics:read"))])
async def overview(
    principal: Principal = Depends(get_principal),
    session: AsyncSession = Depends(get_session),
) -> dict:
    user_ids = await _scope_user_ids(principal, session)
    uf = _user_filter(user_ids)
    now = datetime.now(timezone.utc)
    week_ago = now - timedelta(days=7)
    month_ago = now - timedelta(days=30)

    out: dict = {}
    out["users_total"] = await _count(session, User, uf)
    out["users_new_7d"] = await _count(session, User, uf, User.created_at >= week_ago)
    out["users_new_30d"] = await _count(session, User, uf, User.created_at >= month_ago)

    # Lead scoping mirrors access.lead_scope_conditions: a team_manager sees
    # leads of his team's users AND leads assigned to them (an unassigned
    # central pool is global-only). analyst/owner/service → all leads.
    lead_conditions: list = []
    if user_ids is not None:  # team_manager
        lead_conditions.append(
            or_(
                Lead.user_id.in_(user_ids),
                Lead.assigned_user_id.in_(user_ids),
            )
        )
    out["leads_total"] = await _count(session, Lead, *lead_conditions)
    out["leads_personal"] = await _count(
        session, Lead, *lead_conditions, Lead.type == "personal"
    )
    out["leads_central"] = await _count(
        session, Lead, *lead_conditions, Lead.type == "central"
    )
    if user_ids is None:
        out["leads_central_unassigned"] = await _count(
            session,
            Lead,
            (Lead.type == "central"),
            Lead.assigned_user_id.is_(None),
        )
    else:
        out["leads_central_unassigned"] = None
    teams_condition = (
        Team.id.in_(await managed_team_ids(session, principal.user.id))
        if user_ids is not None and "team_manager" in user_role_codes(principal)
        else None
    )
    out["teams_total"] = await _count(session, Team, teams_condition)
    out["consultations_total"] = await _count(session, 
        Consultation,
        Consultation.user_id.in_(user_ids) if user_ids is not None else None,
    )

    # Registration verification funnel (counts of facts, not PII detail).
    verif_user_join = (
        RegistrationVerification.user_id.in_(user_ids)
        if user_ids is not None
        else None
    )
    out["registrations_confirmed"] = await _count(session, 
        RegistrationVerification,
        verif_user_join,
        RegistrationVerification.status == "registration_confirmed",
    )
    out["memberships_active"] = await _count(session, 
        RegistrationVerification,
        verif_user_join,
        RegistrationVerification.status == "active_membership_confirmed",
    )
    out["registrations_rejected"] = await _count(session, 
        RegistrationVerification,
        verif_user_join,
        RegistrationVerification.status == "rejected",
    )

    # Content publications (performance feedback, ТЗ §4.11-9).
    pub_user_join = (
        ContentPublication.created_by.in_(user_ids)
        if user_ids is not None and "team_manager" in user_role_codes(principal)
        else None
    )
    for st in ("approved", "published", "blocked", "failed", "pending", "rejected"):
        out[f"publications_{st}"] = await _count(session, 
            ContentPublication, pub_user_join, ContentPublication.status == st
        )
    out["share_links_active"] = await _count(session, 
        ShareLink,
        ShareLink.is_active.is_(True),
        *(
            [ShareLink.created_by.in_(user_ids)]
            if user_ids is not None and "team_manager" in user_role_codes(principal)
            else []
        ),
    )
    return out


@router.get("/analytics/funnel/{funnel_type}",
            dependencies=[Depends(require_permission("analytics:read"))])
async def funnel_analytics(
    funnel_type: str,
    principal: Principal = Depends(get_principal),
    session: AsyncSession = Depends(get_session),
) -> dict:
    """Cumulative reach per stage (distinct users who ever entered it) —
    funnel conversion without PII detail (REPORTING.md: facts only)."""
    if funnel_type not in ("customer", "partner"):
        from fastapi import HTTPException, status

        raise HTTPException(
            status.HTTP_404_NOT_FOUND, "Unknown funnel type"
        )
    stages = (
        await session.execute(
            select(FunnelStage.code, FunnelStage.position, FunnelStage.name_ru)
            .where(FunnelStage.funnel_type == funnel_type)
            .order_by(FunnelStage.position)
        )
    ).all()
    # TM-scope (review MVP-009/MVP-012): team_manager sees only his team's
    # users (plus lead-attributed users); owner/analyst/service → global
    # aggregated reach (no PII rows).
    user_ids = await crm_visible_user_ids(principal, session)
    hist_condition = (
        UserFunnelStageHistory.user_id.in_(user_ids)
        if user_ids is not None
        else None
    )
    reach_rows = await session.execute(
        select(
            UserFunnelStageHistory.stage_code,
            func.count(func.distinct(UserFunnelStageHistory.user_id)),
        )
        .where(
            UserFunnelStageHistory.funnel_type == funnel_type,
            *([hist_condition] if hist_condition is not None else []),
        )
        .group_by(UserFunnelStageHistory.stage_code)
    )
    reach = {code: count for code, count in reach_rows.all()}
    stages_out = [
        {
            "code": code,
            "position": position,
            "name_ru": name_ru,
            "users_reached": reach.get(code, 0),
        }
        for code, position, name_ru in stages
    ]
    hist_rows = (
        await session.execute(
            select(
                UserFunnelStageHistory.user_id,
                UserFunnelStageHistory.stage_code,
                UserFunnelStageHistory.entered_at,
                UserFunnelStageHistory.id,
            ).where(
                UserFunnelStageHistory.funnel_type == funnel_type,
                *([hist_condition] if hist_condition is not None else []),
            )
        )
    ).all()
    latest: dict[int, str] = {}
    for user_id, stage_code, entered_at, row_id in sorted(
        hist_rows, key=lambda r: (r[2], r[3])
    ):
        latest[user_id] = stage_code
    current_distribution: dict[str, int] = {}
    for code in latest.values():
        current_distribution[code] = current_distribution.get(code, 0) + 1

    return {
        "funnel_type": funnel_type,
        "stages": stages_out,
        "users_in_funnel": len(latest),
        "current_distribution": current_distribution,
    }


@router.get("/analytics/campaigns",
            dependencies=[Depends(require_permission("analytics:read"))])
async def campaign_analytics(
    principal: Principal = Depends(get_principal),
    session: AsyncSession = Depends(get_session),
) -> dict:
    """Performance Feedback per share link (ТЗ §4.11-9): touches → leads →
    registered users. Costs/CPC are not tracked in the MVP (no expenses
    entity yet) — reported as null."""
    user_ids = await _scope_user_ids(principal, session)
    links_stmt = select(ShareLink).order_by(ShareLink.id)
    if user_ids is not None:
        links_stmt = links_stmt.where(ShareLink.created_by.in_(user_ids))
    links = (
        await session.execute(links_stmt)
    ).scalars().all()
    out = []
    for link in links:
        touches = (
            await session.scalar(
                select(func.count()).select_from(TouchEvent).where(
                    TouchEvent.share_link_id == link.id
                )
            )
        ) or 0
        link_users = (
            await session.execute(
                select(TouchEvent.user_id).where(
                    TouchEvent.share_link_id == link.id,
                    TouchEvent.user_id.is_not(None),
                )
            )
        ).scalars().all()
        user_ids = set(link_users)
        leads_count = registered = 0
        if user_ids:
            leads_count = (
                await session.scalar(
                    select(func.count()).select_from(Lead).where(
                        Lead.user_id.in_(user_ids)
                    )
                )
            ) or 0
            registered = (
                await session.scalar(
                    select(func.count(func.distinct(RegistrationVerification.user_id))).where(
                        RegistrationVerification.user_id.in_(user_ids),
                        RegistrationVerification.status
                        == "registration_confirmed",
                    )
                )
            ) or 0
        # D-013 interim: original currency stored as-is; costs grouped by
        # currency WITHOUT conversion. CPC/CPL computed per currency only
        # when the denominator (touches/leads) is positive.
        expense_rows = await session.execute(
            select(CampaignExpense.currency, func.sum(CampaignExpense.amount))
            .where(CampaignExpense.share_link_id == link.id)
            .group_by(CampaignExpense.currency)
        )
        costs = {currency: total for currency, total in expense_rows.all()}
        cpc = {
            currency: round(total / touches, 2) if touches > 0 else None
            for currency, total in costs.items()
        }
        cpl = {
            currency: round(total / leads_count, 2) if leads_count > 0 else None
            for currency, total in costs.items()
        }
        out.append(
            {
                "share_link_id": link.id,
                "code": link.code,
                "source": link.source,
                "campaign": link.campaign,
                "referrer_type": link.referrer_type,
                "is_active": link.is_active,
                "touches": touches,
                "leads": leads_count,
                "registered_users": registered,
                "cost_by_currency": costs,
                "cpc_by_currency": cpc,
                "cpl_by_currency": cpl,
            }
        )
    total_expenses = (
        await session.execute(
            select(CampaignExpense.currency, func.sum(CampaignExpense.amount))
            .group_by(CampaignExpense.currency)
        )
    ).all()
    return {
        "links": out,
        "total_cost_by_currency": {
            currency: total for currency, total in total_expenses
        },
        "note": "D-013 interim: costs grouped by original currency, no conversion",
    }


@router.get("/analytics/team",
            dependencies=[Depends(require_permission("analytics:read"))])
async def team_analytics(
    principal: Principal = Depends(get_principal),
    session: AsyncSession = Depends(get_session),
) -> dict:
    """Team metrics (ТЗ §4.13 Team Dashboard subset). Active Partner metrics
    are pending D-011 (no observable criterion yet) — reported as null."""
    if isinstance(principal, ServicePrincipal) or "owner" in user_role_codes(
        principal
    ):
        partner_rows = (
            await session.execute(
                select(User.id, User.display_name).join(
                    UserRole, UserRole.user_id == User.id
                )
                .join(Role, Role.id == UserRole.role_id)
                .where(Role.code == "partner")
            )
        ).all()
    else:
        # team_manager: only partners of his managed teams
        team_users = await managed_team_user_ids(
            session, await managed_team_ids(session, principal.user.id)
        )
        partner_rows = (
            await session.execute(
                select(User.id, User.display_name)
                .join(UserRole, UserRole.user_id == User.id)
                .join(Role, Role.id == UserRole.role_id)
                .where(Role.code == "partner", User.id.in_(team_users))
                .distinct()
            )
        ).all()
    partners = []
    for pid, name in partner_rows:
        leads = (
            await session.scalar(
                select(func.count()).select_from(Lead).where(
                    Lead.assigned_user_id == pid
                )
            )
        ) or 0
        consultations = (
            await session.scalar(
                select(func.count())
                .select_from(Consultation)
                .join(Lead, Lead.user_id == Consultation.user_id)
                .where(Lead.assigned_user_id == pid)
            )
        ) or 0
        registered = (
            await session.scalar(
                select(func.count(func.distinct(RegistrationVerification.user_id)))
                .select_from(RegistrationVerification)
                .join(Lead, Lead.user_id == RegistrationVerification.user_id)
                .where(
                    Lead.assigned_user_id == pid,
                    RegistrationVerification.status == "registration_confirmed",
                )
            )
        ) or 0
        partners.append(
            {
                "user_id": pid,
                "display_name": name,
                "assigned_leads": leads,
                "consultations": consultations,
                "registered_users": registered,
                "active_partners_metric": None,  # D-011 open
            }
        )
    partners.sort(key=lambda p: -p["assigned_leads"])
    return {
        "partners_count": len(partners),
        "partners": partners,
        "note": "Active Partner criterion is pending (D-011); "
        "registered ≠ active partner (ТЗ §4.7)",
    }


@router.get("/analytics/retention",
            dependencies=[Depends(require_permission("analytics:read"))])
async def retention_analytics(
    principal: Principal = Depends(get_principal),
    session: AsyncSession = Depends(get_session),
) -> dict:
    """Retention snapshot: registration status facts + retained reach
    (ТЗ §4.14 Retention/Churn; churn reasons live in rejected notes)."""
    user_ids = await crm_visible_user_ids(principal, session)
    status_rows = await session.execute(
        select(RegistrationVerification.status, func.count())
        .where(*([RegistrationVerification.user_id.in_(user_ids)] if user_ids is not None else []))
        .group_by(RegistrationVerification.status)
    )
    by_status = {status: count for status, count in status_rows.all()}
    retained = (
        await session.scalar(
            select(func.count(func.distinct(UserFunnelStageHistory.user_id))).where(
                UserFunnelStageHistory.funnel_type == "customer",
                UserFunnelStageHistory.stage_code == "retained_customer",
            )
        )
    ) or 0
    churn_rows = await session.execute(
        select(RegistrationVerification.note, func.count())
        .where(
            RegistrationVerification.status == "rejected",
            RegistrationVerification.note.is_not(None),
        )
        .group_by(RegistrationVerification.note)
    )
    churn_by_reason = {note: count for note, count in churn_rows.all()}
    return {
        "verifications_by_status": by_status,
        "retained_customers_reached": retained,
        "churn_by_reason": churn_by_reason,
        "note": "churn reasons are stored per rejected record (loss_reasons in "
        "the per-user summary); aggregation by reason — implemented MVP-012",
    }


@router.get("/analytics/audience",
            dependencies=[Depends(require_permission("analytics:read"))])
async def audience_segments(
    principal: Principal = Depends(get_principal),
    session: AsyncSession = Depends(get_session),
) -> dict:
    """Audience segmentation from existing data (ТЗ §4.13 Audience): users
    by country/locale, intents distribution, registration status facts.
    Aggregated only — no PII rows (analyst-safe)."""
    user_ids = await _scope_user_ids(principal, session)
    uf = _user_filter(user_ids)

    async def _group(model_col, base_condition):
        rows = await session.execute(
            select(model_col, func.count()).where(*([base_condition] if base_condition is not None else [])).group_by(model_col)
        )
        return {str(key): count for key, count in rows.all()}

    by_country = await _group(User.country_code, uf)
    by_locale = await _group(User.locale, uf)

    intent_rows = await session.execute(
        select(Intent.code, func.count(func.distinct(UserIntent.user_id)))
        .join(UserIntent, UserIntent.intent_id == Intent.id)
        .where(*([UserIntent.user_id.in_(user_ids)] if user_ids is not None else []))
        .group_by(Intent.code)
    )
    by_intent = {code: count for code, count in intent_rows.all()}

    verif_rows = await session.execute(
        select(RegistrationVerification.status, func.count(func.distinct(RegistrationVerification.user_id)))
        .where(*([RegistrationVerification.user_id.in_(user_ids)] if user_ids is not None else []))
        .group_by(RegistrationVerification.status)
    )
    by_registration_status = {status: count for status, count in verif_rows.all()}

    funnel_rows = await session.execute(
        select(
            UserFunnelStageHistory.funnel_type,
            UserFunnelStageHistory.stage_code,
            func.count(func.distinct(UserFunnelStageHistory.user_id)),
        )
        .where(*([UserFunnelStageHistory.user_id.in_(user_ids)] if user_ids is not None else []))
        .group_by(
            UserFunnelStageHistory.funnel_type,
            UserFunnelStageHistory.stage_code,
        )
    )
    by_funnel: dict[str, dict[str, int]] = {}
    for ftype, code, count in funnel_rows.all():
        by_funnel.setdefault(ftype, {})[code] = count

    return {
        "users_total": await _count(session, User, uf),
        "by_country": by_country,
        "by_locale": by_locale,
        "by_intent": by_intent,
        "by_registration_status": by_registration_status,
        "funnel_reach": by_funnel,
    }


async def _require_owner(principal: Principal) -> None:
    """ai_results.detail carries user free text (input_text) — owner-only
    per the access matrix (owner = все данные проекта, ТЗ §4.8)."""
    if isinstance(principal, ServicePrincipal):
        return
    if "owner" not in user_role_codes(principal):
        from fastapi import HTTPException, status

        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Owner role required for AI results detail",
        )


@router.get("/ai/stats",
            dependencies=[Depends(require_permission("analytics:read"))])
async def ai_stats(
    principal: Principal = Depends(get_principal),
    session: AsyncSession = Depends(get_session),
) -> dict:
    """Aggregated AI journal statistics — NO free-text exposure (PII)."""
    by_task_rows = await session.execute(
        select(AiResult.task_type, func.count()).group_by(AiResult.task_type)
    )
    by_task = {task: count for task, count in by_task_rows.all()}
    by_model_rows = await session.execute(
        select(AiResult.model, func.count()).group_by(AiResult.model)
    )
    by_model = {model: count for model, count in by_model_rows.all()}
    review_rows = await session.execute(
        select(AiResult.review_status, func.count())
        .group_by(AiResult.review_status)
    )
    by_review = {
        (status if status is not None else "null"): count
        for status, count in review_rows.all()
    }
    total = await session.scalar(select(func.count()).select_from(AiResult)) or 0
    return {"total": total, "by_task_type": by_task, "by_model": by_model, "by_review_status": by_review}


@router.get("/ai/results",
            dependencies=[Depends(require_permission("users:read"))])
async def ai_results(
    principal: Principal = Depends(get_principal),
    session: AsyncSession = Depends(get_session),
    task_type: str | None = None,
    review_status: str | None = None,
    limit: int = Query(50, ge=1, le=200),
    offset: int = Query(0, ge=0),
) -> dict:
    """AI journal detail — OWNER ONLY (input_text carries user free text).

    Service principal (bot/pipeline monitoring) is allowed."""
    await _require_owner(principal)
    filters = []
    if task_type:
        filters.append(AiResult.task_type == task_type)
    if review_status:
        filters.append(AiResult.review_status == review_status)
    total = await session.scalar(
        select(func.count()).select_from(AiResult).where(*filters)
    )
    rows = await session.execute(
        select(AiResult)
        .where(*filters)
        .order_by(AiResult.id.desc())
        .limit(limit)
        .offset(offset)
    )
    items = [
        {
            "id": r.id,
            "task_type": r.task_type,
            "user_id": r.user_id,
            "input_text": r.input_text,
            "output_json": r.output_json,
            "model": r.model,
            "confidence": r.confidence,
            "duration_ms": r.duration_ms,
            "blocked_reason": r.blocked_reason,
            "review_status": r.review_status,
            "created_at": r.created_at,
        }
        for r in rows.scalars().all()
    ]
    return {"total": total or 0, "items": items}


@router.get("/analytics/geo",
            dependencies=[Depends(require_permission("analytics:read"))])
async def geo_distribution(
    principal: Principal = Depends(get_principal),
    session: AsyncSession = Depends(get_session),
) -> dict:
    """User counts per country (Geo Analytics map, ТЗ §4.13). Aggregates
    only — no PII rows (analyst-safe); team_manager sees his scoped
    subset, same scoping as the rest of /analytics."""
    user_ids = await _scope_user_ids(principal, session)
    conditions = [User.country_code.is_not(None)]
    if user_ids is not None:
        conditions.append(_user_filter(user_ids))
    rows = await session.execute(
        select(func.upper(User.country_code), func.count())
        .where(*conditions)
        .group_by(func.upper(User.country_code))
    )
    return {
        "countries": [
            {"country_code": code, "users": count} for code, count in rows.all()
        ]
    }


@router.get("/analytics/geo/{country_code}/users",
            dependencies=[Depends(require_permission("users:read"))])
async def geo_country_users(
    country_code: str,
    principal: Principal = Depends(get_principal),
    session: AsyncSession = Depends(get_session),
) -> dict:
    """Users of one country for the map popup. PII rows → ``users:read``
    with the D-018 interim scope (owner → all, team_manager → his teams),
    the same rule as GET /users."""
    visible = await visible_user_ids(principal, session)
    filters = [func.upper(User.country_code) == country_code.upper()]
    if visible is not None:
        if not visible:
            return {"country_code": country_code.upper(), "total": 0, "items": []}
        filters.append(User.id.in_(visible))
    rows = await session.execute(select(User).where(*filters).order_by(User.id))
    users_list = rows.scalars().all()
    tg_usernames: dict[int, str | None] = {}
    if users_list:
        tg_usernames = {
            acc.user_id: acc.username
            for acc in (
                await session.execute(
                    select(TelegramAccount).where(
                        TelegramAccount.user_id.in_([u.id for u in users_list])
                    )
                )
            )
            .scalars()
            .all()
        }
    items = []
    for u in users_list:
        username = tg_usernames.get(u.id)
        # Telegram users are identified by @nickname; email is exposed only
        # for CRM staff/partners who have no Telegram link (owner review).
        email = None if username is not None else u.email
        items.append(
            {
                "id": u.id,
                "handle": f"@{username}" if username else (u.email or "—"),
                "telegram_username": username,
                "email": email,
                "display_name": u.display_name,
                "status": u.status,
                "locale": u.locale,
            }
        )
    return {"country_code": country_code.upper(), "total": len(items), "items": items}


# --- Audience categories (D-035 Этап B, owner request 03.12.2026) -----------


@router.get("/analytics/acquisition",
            dependencies=[Depends(require_permission("analytics:read"))])
async def acquisition_summary(
    principal: Principal = Depends(get_principal),
    session: AsyncSession = Depends(get_session),
) -> dict:
    """Three audience categories of the acquisition model (D-035 §3):

    * Channel Audience — `getChatMemberCount` per active Telegram channel
      (Telegram does not expose the subscriber list, only the count and
      per-user membership); ``null`` when BOT_TOKEN is not configured.
    * Bot Users — distinct users that launched the bot (TelegramAccount).
    * Qualified Leads — distinct users with a declared intent (UserIntent).

    Global aggregates (no personal data); channel subscriber counts come
    from Telegram live — every call may differ."""
    # Channel Audience: live Telegram counts for active channels.
    channels = (
        await session.execute(
            select(PublishingChannel)
            .where(
                PublishingChannel.kind == "telegram",
                PublishingChannel.is_active.is_(True),
            )
            .order_by(PublishingChannel.id)
        )
    ).scalars().all()

    settings = get_settings()
    bot_token = settings.bot_token
    subscribers: dict[int, int | None] = {}
    telegram_error: str | None = None
    bot: Bot | None = None
    if bot_token:
        from aiogram import Bot

        try:
            # A short session timeout keeps the request bounded even if
            # Telegram is slow (review D-035 Этап B P2-2).
            bot = Bot(
                token=bot_token,
                session=AiohttpSession(timeout=10),
            )
            failed = 0
            for channel in channels:
                try:
                    subscribers[channel.id] = (
                        await bot.get_chat_member_count(channel.chat_id)
                    )
                except Exception as exc:  # noqa: BLE001 — one bad channel must
                    # not break the whole summary; its count becomes null.
                    logger.warning(
                        "getChatMemberCount failed for %s: %s",
                        channel.code,
                        exc,
                    )
                    subscribers[channel.id] = None
                    failed += 1
            if channels and failed == len(channels):
                # Every live call failed with a valid-format token → the
                # Telegram API itself is unreachable; explain the «н/д»s
                # (review D-035 Этап B P2-1).
                telegram_error = (
                    "Telegram API недоступен — счётчик подписчиков "
                    "временно недоступен"
                )
        except Exception as exc:  # noqa: BLE001 — a malformed token or a
            # Telegram-wide failure degrades to null counts, never a 500
            # (review D-035 Этап B P2-1). The message is stable — exception
            # payloads are logged, never echoed to the UI.
            logger.warning("Audience Telegram call failed: %s", exc)
            telegram_error = "Telegram недоступен — счётчик подписчиков недоступен"
            subscribers = {channel.id: None for channel in channels}
        finally:
            if bot is not None:
                await bot.session.close()
    else:
        telegram_error = "BOT_TOKEN не настроен — счётчик подписчиков недоступен"

    # Bot Users: distinct users that launched the bot (Telegram account).
    bot_users = (
        await session.execute(
            select(func.count(func.distinct(TelegramAccount.user_id)))
        )
    ).scalar_one()

    # Qualified Leads: distinct users with a declared intent (MVP-005
    # self-declaration / AI proposal confirmed — the current-state table).
    qualified_leads = (
        await session.execute(
            select(func.count(func.distinct(UserIntent.user_id)))
        )
    ).scalar_one()

    channel_rows = [
        {
            "channel_id": channel.id,
            "code": channel.code,
            "language": channel.language,
            "subscribers": subscribers.get(channel.id),
        }
        for channel in channels
    ]
    return {
        "bot_users": bot_users,
        "qualified_leads": qualified_leads,
        "telegram_available": bot_token != "",
        "telegram_error": telegram_error,
        "channels": channel_rows,
    }

@router.get("/analytics/content-mix",
            dependencies=[Depends(require_permission("analytics:read"))])
async def content_mix(
    principal: Principal = Depends(get_principal),
    session: AsyncSession = Depends(get_session),
    language: str | None = Query(None, pattern="^(ru|en)$"),
    days: int = Query(30, ge=0, le=365),
) -> dict:
    """Editorial content mix of the channel vs the target shares of the
    content model (D-035 §4, Этап D).

    Counts DELIVERED publications (status='published') grouped by the
    classifier topic bucket of the content item over the window (days=0 →
    all time), optionally per channel language. The six channel categories
    are the target buckets; legacy coarse topics map onto them; items the
    classifier could not categorize land in 'uncategorized' (target 0).

    Aggregates only — no personal data.

    Per category the response also carries ``returns`` — touch events
    through the publications' CTA campaign links (D-035 Этап C), grouped
    by the material's category; the window applies to the touch time, so a
    link delivered earlier may still collect returns inside the window.
    Deviations from the target shares generate auto-reminders in the
    organizer (one task per rule per day, D-037) — failures are logged and
    never break the analytics response."""
    buckets = {row["category"]: row for row in CHANNEL_CONTENT_TARGETS}

    filters = [ContentPublication.status == "published"]
    if language:
        filters.append(PublishingChannel.language == language)
    if days > 0:
        cutoff = datetime.now(timezone.utc) - timedelta(days=days)
        filters.append(ContentPublication.published_at >= cutoff)

    rows = (
        await session.execute(
            select(ContentItem.topic, func.count())
            .select_from(ContentPublication)
            .join(PublishingChannel, PublishingChannel.id == ContentPublication.channel_id)
            .join(ContentItem, ContentItem.id == ContentPublication.content_item_id)
            .where(*filters)
            .group_by(ContentItem.topic)
        )
    ).all()

    counts: dict[str, int] = {}
    for topic, count in rows:
        if topic is None:
            bucket = "uncategorized"
        elif topic in buckets:
            bucket = topic
        else:
            bucket = LEGACY_TOPIC_BUCKET.get(topic, "uncategorized")
        counts[bucket] = counts.get(bucket, 0) + count
    total = sum(counts.values())

    # Returns per category (D-035): touch events through the campaign CTA
    # links of delivered publications, window on the touch time.
    touch_filters = [ContentPublication.status == "published"]
    if language:
        touch_filters.append(PublishingChannel.language == language)
    if days > 0:
        cutoff = datetime.now(timezone.utc) - timedelta(days=days)
        touch_filters.append(TouchEvent.created_at >= cutoff)
    touch_rows = (
        await session.execute(
            select(ContentItem.topic, func.count())
            .select_from(TouchEvent)
            .join(ShareLink, ShareLink.id == TouchEvent.share_link_id)
            .join(
                ContentPublication,
                ContentPublication.cta_share_link_id == ShareLink.id,
            )
            .join(
                PublishingChannel,
                PublishingChannel.id == ContentPublication.channel_id,
            )
            .join(ContentItem, ContentItem.id == ContentPublication.content_item_id)
            .where(*touch_filters)
            .group_by(ContentItem.topic)
        )
    ).all()
    returns: dict[str, int] = {}
    for topic, count in touch_rows:
        if topic is None:
            bucket = "uncategorized"
        elif topic in buckets:
            bucket = topic
        else:
            bucket = LEGACY_TOPIC_BUCKET.get(topic, "uncategorized")
        returns[bucket] = returns.get(bucket, 0) + count
    total_returns = sum(returns.values())

    items = []
    for row in CHANNEL_CONTENT_TARGETS:
        count = counts.get(row["category"], 0)
        cat_returns = returns.get(row["category"], 0)
        items.append({
            "category": row["category"],
            "label_ru": row["label_ru"],
            "label_en": row["label_en"],
            "count": count,
            "actual_pct": round(count * 100 / total, 1) if total else 0.0,
            "target_pct": row["target_pct"],
            "returns": cat_returns,
            "returns_pct": (
                round(cat_returns * 100 / total_returns, 1)
                if total_returns
                else 0.0
            ),
        })
    uncategorized = counts.get("uncategorized", 0)
    uncategorized_returns = returns.get("uncategorized", 0)
    if uncategorized or uncategorized_returns:
        items.append({
            "category": "uncategorized",
            "label_ru": "Без категории",
            "label_en": "Uncategorized",
            "count": uncategorized,
            "actual_pct": round(uncategorized * 100 / total, 1) if total else 0.0,
            "target_pct": 0,
            "returns": uncategorized_returns,
            "returns_pct": (
                round(uncategorized_returns * 100 / total_returns, 1)
                if total_returns
                else 0.0
            ),
        })
    result = {
        "total": total,
        "total_returns": total_returns,
        "window_days": days,
        "language": language,
        "items": items,
    }

    # Auto-reminders (D-037): mix deviations → organizer task for today,
    # assigned to the owner role. Must never break the analytics response.
    actor_id = (
        None
        if principal is None or isinstance(principal, ServicePrincipal)
        else principal.user.id
    )
    try:
        await generate_mix_reminders(session, result, actor_id)
    except Exception:  # noqa: BLE001 — the reminder is best-effort UI sugar
        logger.exception("content-mix reminder generation failed")
    return result
