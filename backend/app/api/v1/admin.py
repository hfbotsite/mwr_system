"""Web Admin dashboard stats (MVP-007, DASHBOARD.md).

Permission chain: ``users:read`` AND ``leads:read`` (a user holding only
one of them gets 403). Scoping: owner / service → global counters;
team_manager → counters over his managed teams (D-018 interim rule). The
centralized pool size (``leads_central_unassigned``) is reported only for
the global scope — team managers see central leads only after assignment
(LEAD_MANAGEMENT.md).
"""

from datetime import datetime, timedelta, timezone

import logging

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy import func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.auth import Principal, ServicePrincipal, get_principal, require_permission
from app.core.db import get_session
from app.models.crm import Lead, Team
from app.models.identity import User
from app.models.marketing import ShareLink, TouchEvent
from app.models.registration import Consultation, RegistrationVerification
from app.schemas.admin import AdminStatsOut
from app.services.access import managed_team_ids, managed_team_user_ids, user_role_codes
from app.services.reminders import ensure_owner_task_once

router = APIRouter()

logger = logging.getLogger("tgi.admin")

@router.get(
    "/admin/stats",
    response_model=AdminStatsOut,
    dependencies=[
        Depends(require_permission("users:read")),
        Depends(require_permission("leads:read")),
    ],
)
async def admin_stats(
    principal: Principal = Depends(get_principal),
    session: AsyncSession = Depends(get_session),
    period: int = Query(7),
) -> AdminStatsOut:
    # Manual check, not Literal[int]: FastAPI validates query strings
    # against Literal[int] without numeric coercion (7 → "7" → 422).
    if period not in (0, 7, 30):
        raise HTTPException(
            status_code=422,
            detail="period must be one of [0, 7, 30] (0 = all time)",
        )
    cutoff = (
        datetime.now(timezone.utc) - timedelta(days=period)
        if period > 0
        else None
    )

    if isinstance(principal, ServicePrincipal) or "owner" in user_role_codes(
        principal
    ):
        scope = "global"
        user_condition = None
        personal_condition = Lead.type == "personal"
        central_condition = Lead.type == "central"
        central_unassigned_condition = (Lead.type == "central") & (
            Lead.assigned_user_id.is_(None)
        )
        team_condition = None
        link_condition = ShareLink.is_active.is_(True)
        consultation_condition = None
    else:
        scope = "team"
        team_ids = await managed_team_ids(session, principal.user.id)
        team_users = await managed_team_user_ids(session, team_ids)
        if not team_users:
            return AdminStatsOut(
                scope="team",
                period_days=period,
                users_total=0,
                users_new=0,
                leads_personal=0,
                leads_central=0,
                leads_central_unassigned=None,
                teams_total=len(team_ids),
                share_links_active=0,
                bot_returns=0,
                consultations_total=0,
                consultations_new=0,
                consultations_open=0,
                consultations_pending=0,
            )
        user_condition = User.id.in_(team_users)
        personal_condition = (Lead.type == "personal") & (
            or_(
                Lead.assigned_user_id.in_(team_users),
                Lead.user_id.in_(team_users),
            )
        )
        central_condition = (Lead.type == "central") & (
            Lead.assigned_user_id.in_(team_users)
        )
        central_unassigned_condition = None
        team_condition = Team.id.in_(team_ids)
        link_condition = ShareLink.is_active.is_(True) & (
            ShareLink.created_by.in_(team_users)
        )
        consultation_condition = Consultation.user_id.in_(team_users)

    async def _count(model, *conditions) -> int:
        active = [c for c in conditions if c is not None]
        stmt = select(func.count()).select_from(model)
        if active:
            stmt = stmt.where(*active)
        return (await session.scalar(stmt)) or 0

    users_total = await _count(User, user_condition)
    users_new = await _count(
        User, user_condition, User.created_at >= cutoff if cutoff else None
    )
    leads_personal = await _count(Lead, personal_condition)
    leads_central = await _count(Lead, central_condition)
    teams_rows = await session.execute(
        select(Team.id).where(*([team_condition] if team_condition is not None else []))
    )
    teams_total = len(teams_rows.scalars().all())
    share_links_active = await _count(ShareLink, link_condition)
    consultations_total = await _count(Consultation, consultation_condition)
    consultations_new = await _count(
        Consultation,
        consultation_condition,
        Consultation.created_at >= cutoff if cutoff else None,
    )
    # D-052: requests still waiting for an employee — the consultations
    # queue tile (the period counter above is reported separately).
    consultations_open = await _count(
        Consultation, consultation_condition, Consultation.status == "new"
    )
    # Returns into the bot (D-035): touches through share links within the
    # period (rows with share_link_id NULL — link deleted via SET NULL — are
    # not link returns); TM scope counts only links created by team users.
    touch_conditions = [TouchEvent.share_link_id.isnot(None)]
    if cutoff is not None:
        touch_conditions.append(TouchEvent.created_at >= cutoff)
    if scope == "team" and team_users:
        team_link_ids = select(ShareLink.id).where(
            ShareLink.created_by.in_(team_users)
        )
        touch_conditions.append(TouchEvent.share_link_id.in_(team_link_ids))
    bot_returns = await _count(TouchEvent, *touch_conditions)
    # Registrations awaiting manual confirmation — verification is done
    # by a human in CRM (REGISTRATION_VERIFICATION.md); the current status
    # is the latest record per user. max(id) is the accepted approximation
    # of the canonical (created_at, id) order for this dashboard counter
    # (append-only history; transaction-time ties are rare and read-only).
    pending_conditions = []
    if scope == "team" and team_users:
        pending_conditions.append(
            RegistrationVerification.user_id.in_(team_users)
        )
    latest_rows = (
        await session.execute(
            select(RegistrationVerification)
            .where(
                RegistrationVerification.id.in_(
                    select(func.max(RegistrationVerification.id)).group_by(
                        RegistrationVerification.user_id
                    )
                ),
                *pending_conditions,
            )
        )
    ).scalars().all()
    consultations_pending = sum(
        1 for r in latest_rows if r.status == "awaiting_confirmation"
    )

    central_unassigned: int | None = None
    if scope == "global":
        central_unassigned = await _count(Lead, central_unassigned_condition)
        # D-038 (second application of the D-037 mechanism): an
        # unassigned central pool is an actionable deviation — one
        # reminder per day to the owner role. Best-effort: a reminder
        # failure must not break the stats response.
        if central_unassigned > 0:
            actor_id = (
                None
                if isinstance(principal, ServicePrincipal)
                else principal.user.id
            )
            try:
                await ensure_owner_task_once(
                    session,
                    marker="auto-rule:central-pool",
                    title=(f"Нераспределённых central-лидов: "
                           f"{central_unassigned} — назначьте ответственных"),
                    note=("Создано автоматически: общий пул лидов без "
                          "назначенного ответственного. Раздел Лиды CRM → "
                          "фильтр «нераспределённые»."),
                    actor_id=actor_id,
                )
            except Exception:  # noqa: BLE001
                logger.exception("central-pool reminder generation failed")

    return AdminStatsOut(
        scope=scope,
        period_days=period,
        users_total=users_total,
        users_new=users_new,
        leads_personal=leads_personal,
        leads_central=leads_central,
        leads_central_unassigned=central_unassigned,
        teams_total=teams_total,
        share_links_active=share_links_active,
        bot_returns=bot_returns,
        consultations_total=consultations_total,
        consultations_new=consultations_new,
        consultations_open=consultations_open,
        consultations_pending=consultations_pending,
    )
