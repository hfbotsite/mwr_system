"""Web Admin dashboard stats (MVP-007, DASHBOARD.md).

Permission chain: ``users:read`` AND ``leads:read`` (a user holding only
one of them gets 403). Scoping: owner / service → global counters;
team_manager → counters over his managed teams (D-018 interim rule). The
centralized pool size (``leads_central_unassigned``) is reported only for
the global scope — team managers see central leads only after assignment
(LEAD_MANAGEMENT.md).
"""

from datetime import datetime, timedelta, timezone

from fastapi import APIRouter, Depends
from sqlalchemy import func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.auth import Principal, ServicePrincipal, get_principal, require_permission
from app.core.db import get_session
from app.models.crm import Lead, Team
from app.models.identity import User
from app.models.marketing import ShareLink
from app.models.registration import Consultation
from app.schemas.admin import AdminStatsOut
from app.services.access import managed_team_ids, managed_team_user_ids, user_role_codes

router = APIRouter()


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
) -> AdminStatsOut:
    week_ago = datetime.now(timezone.utc) - timedelta(days=7)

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
                users_total=0,
                users_new_7d=0,
                leads_personal=0,
                leads_central=0,
                leads_central_unassigned=None,
                teams_total=len(team_ids),
                share_links_active=0,
                consultations_total=0,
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
    users_new_7d = await _count(User, user_condition, User.created_at >= week_ago)
    leads_personal = await _count(Lead, personal_condition)
    leads_central = await _count(Lead, central_condition)
    teams_rows = await session.execute(
        select(Team.id).where(*([team_condition] if team_condition is not None else []))
    )
    teams_total = len(teams_rows.scalars().all())
    share_links_active = await _count(ShareLink, link_condition)
    consultations_total = await _count(Consultation, consultation_condition)

    central_unassigned: int | None = None
    if scope == "global":
        central_unassigned = await _count(Lead, central_unassigned_condition)

    return AdminStatsOut(
        scope=scope,
        users_total=users_total,
        users_new_7d=users_new_7d,
        leads_personal=leads_personal,
        leads_central=leads_central,
        leads_central_unassigned=central_unassigned,
        teams_total=teams_total,
        share_links_active=share_links_active,
        consultations_total=consultations_total,
    )
