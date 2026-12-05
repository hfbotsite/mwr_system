"""Team management endpoints (CRM module, MVP-002).

Access model (TEAM_HIERARCHY.md): the project owner (owner role) sees and
manages everything; a team is created by its owning user; only the team's
owning user or the project owner may change team composition.
"""

from datetime import date, datetime, timedelta, timezone

from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.auth import (
    Principal,
    ServicePrincipal,
    get_principal,
    require_permission,
    user_permissions,
)
from app.core.db import get_session
from app.models.crm import Lead, Team, TeamMembership
from app.models.content import ContentItem, ContentPublication, SchedulerTask
from app.models.identity import Role, TelegramAccount, User, UserRole
from app.schemas.crm import (
    TeamCreate,
    TeamDetailOut,
    TeamMemberAdd,
    TeamMembershipOut,
    TeamOut,
    TeamMemberOverviewOut,
    TeamOverviewOut,
)
from app.services.access import (
    TEAM_FORBIDDEN_DETAIL,
    can_manage_team_members,
    can_read_team,
    membership_team_ids,
    visible_team_ids,
)

router = APIRouter()

MEMBER_MANAGEMENT_FORBIDDEN_DETAIL = (
    "Only the team owner or the project owner can manage team members"
)


@router.post(
    "/teams",
    response_model=TeamOut,
    status_code=status.HTTP_201_CREATED,
)
async def create_team(
    payload: TeamCreate,
    principal: Principal = Depends(require_permission("teams:manage")),
    session: AsyncSession = Depends(get_session),
) -> Team:
    owner_user_id: int | None
    if isinstance(principal, ServicePrincipal):
        # Trusted services may create teams on behalf of users; the owning
        # user is taken from the body and stays unset when omitted.
        owner_user_id = payload.owner_user_id
        if owner_user_id is not None and await session.get(User, owner_user_id) is None:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                detail="owner_user_id does not exist",
            )
    else:
        owner_user_id = principal.user.id

    team = Team(name=payload.name, owner_user_id=owner_user_id)
    session.add(team)
    try:
        await session.commit()
    except IntegrityError as exc:
        await session.rollback()
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Team violates a database constraint",
        ) from exc
    await session.refresh(team)
    return team


@router.get("/teams", response_model=list[TeamOut])
async def list_teams(
    limit: int = Query(100, ge=1, le=500),
    offset: int = Query(0, ge=0),
    principal: Principal = Depends(require_permission("teams:read")),
    session: AsyncSession = Depends(get_session),
) -> list[Team]:
    team_ids = await visible_team_ids(principal, session)
    stmt = select(Team).order_by(Team.id)
    if team_ids is not None:
        if not team_ids:
            return []
        stmt = stmt.where(Team.id.in_(team_ids))
    stmt = stmt.limit(limit).offset(offset)
    return list((await session.execute(stmt)).scalars().all())


@router.get("/teams/overview", response_model=list[TeamOverviewOut])
async def teams_overview(
    principal: Principal = Depends(require_permission("teams:read")),
    session: AsyncSession = Depends(get_session),
) -> list[TeamOverviewOut]:
    """Productive teams panel (D-040, owner request 05.12.2026): per team —
    the LEADER: the member holding the PLATFORM role `team_manager`
    (owner decision 05.12.2026 — appointment happens through «Назначить
    роль» on the Users page; teams.owner_user_id is the technical creator
    and is NOT shown), the members with their team_role, and three
    per-member counters computed from existing tables (REPORTING.md rule:
    facts, not cached hypotheses):

    * personal_leads — CRM leads type='personal' assigned to the member
      (all time);
    * posts_published — DELIVERED publications (status='published') whose
      content item was authored by the member within the last 30 days
      (owner-approved default);
    * overdue_tasks — open scheduler tasks with task_date < today assigned
      to the member, with the earliest overdue date (the UI deep-links to
      the organizer at that date).

    Scoping mirrors GET /teams: a team_manager sees only his teams.
    Aggregates only — no lead/contact detail here."""
    team_ids = await visible_team_ids(principal, session)
    teams = (
        await session.execute(
            select(Team).order_by(Team.id).where(
                *([] if team_ids is None else [Team.id.in_(team_ids)])
            )
        )
    ).scalars().all()
    if not teams:
        return []

    team_ids_list = [t.id for t in teams]
    memberships = (
        await session.execute(
            select(TeamMembership)
            .where(TeamMembership.team_id.in_(team_ids_list))
            .order_by(TeamMembership.team_id, TeamMembership.id)
        )
    ).scalars().all()

    member_user_ids = sorted({m.user_id for m in memberships})
    all_known_ids = sorted(set(member_user_ids))
    # Name resolution mirrors «Пользователи и группы» (display_name →
    # telegram @username → email). The email step is granted ONLY to
    # users:read holders (owner / TM); partners hold teams:read without
    # users:read and never see emails (D-040 «без ПД»).
    can_see_email = "users:read" in user_permissions(principal)
    names: dict[int, str | None] = {}
    tg_names: dict[int, str] = {}
    if all_known_ids:
        user_rows = (
            await session.execute(select(User).where(User.id.in_(all_known_ids)))
        ).scalars().all()
        if can_see_email:
            tg_rows = (
                await session.execute(
                    select(TelegramAccount).where(
                        TelegramAccount.user_id.in_(all_known_ids),
                        TelegramAccount.username.is_not(None),
                    )
                )
            ).scalars().all()
            for acc in tg_rows:
                tg_names.setdefault(acc.user_id, acc.username)
        for u in user_rows:
            if u.display_name:
                names[u.id] = u.display_name
            elif u.id in tg_names:
                names[u.id] = f"@{tg_names[u.id]}"
            elif can_see_email and u.email:
                names[u.id] = u.email
            else:
                names[u.id] = f"Участник #{u.id}"
    cutoff = datetime.now(timezone.utc) - timedelta(days=30)
    # Overdue semantics are defined by the organizer (date.today(),
    # server-local) — the panel must agree with «Задачи мне».
    today = date.today()

    async def counters_for(user_ids: list[int]) -> tuple[dict[int, int], dict[int, int], dict[int, int], dict[int, object]]:
        """(personal_leads, posts_published, overdue_tasks, earliest_date)
        grouped per user id; empty dicts when no members."""
        if not user_ids:
            return {}, {}, {}, {}
        leads = dict(
            (
                await session.execute(
                    select(Lead.assigned_user_id, func.count())
                    .where(
                        Lead.type == "personal",
                        Lead.assigned_user_id.in_(user_ids),
                    )
                    .group_by(Lead.assigned_user_id)
                )
            ).all()
        )
        posts = dict(
            (
                await session.execute(
                    select(ContentItem.created_by, func.count())
                    .select_from(ContentPublication)
                    .join(ContentItem, ContentItem.id == ContentPublication.content_item_id)
                    .where(
                        ContentPublication.status == "published",
                        ContentPublication.published_at >= cutoff,
                        ContentItem.created_by.in_(user_ids),
                    )
                    .group_by(ContentItem.created_by)
                )
            ).all()
        )
        overdue_rows = (
            await session.execute(
                select(
                    SchedulerTask.assignee_user_id,
                    func.count(),
                    func.min(SchedulerTask.task_date),
                )
                .where(
                    SchedulerTask.is_done.is_(False),
                    SchedulerTask.task_date < today,
                    SchedulerTask.assignee_user_id.in_(user_ids),
                )
                .group_by(SchedulerTask.assignee_user_id)
            )
        ).all()
        overdue = {uid: cnt for uid, cnt, _ in overdue_rows}
        earliest = {uid: d for uid, _, d in overdue_rows}
        return leads, posts, overdue, earliest

    by_team: dict[int, list] = {}
    for m in memberships:
        by_team.setdefault(m.team_id, []).append(m)

    # The leader is the member with the PLATFORM role `team_manager`
    # (D-040 amendment, owner decision 05.12.2026): leadership follows the
    # role assignment made on the Users page — no separate appointment
    # mechanism. Several such members in one team → the first by
    # membership id is reported.
    tm_user_ids: set[int] = set()
    if member_user_ids:
        tm_rows = (
            await session.execute(
                select(User.id)
                .join(UserRole, UserRole.user_id == User.id)
                .join(Role, Role.id == UserRole.role_id)
                .where(
                    User.id.in_(member_user_ids),
                    Role.code == "team_manager",
                )
            )
        ).scalars().all()
        tm_user_ids = set(tm_rows)

    result: list[TeamOverviewOut] = []
    for t in teams:
        members = by_team.get(t.id, [])
        member_ids = [m.user_id for m in members]
        leads, posts, overdue, earliest = await counters_for(member_ids)
        leader = next((m for m in members if m.user_id in tm_user_ids), None)
        result.append(
            TeamOverviewOut(
                team_id=t.id,
                name=t.name,
                leader_user_id=leader.user_id if leader else None,
                leader_name=names.get(leader.user_id) if leader else None,
                members=[
                    TeamMemberOverviewOut(
                        user_id=m.user_id,
                        name=names.get(m.user_id),
                        team_role=m.team_role,
                        personal_leads=leads.get(m.user_id, 0),
                        posts_published=posts.get(m.user_id, 0),
                        overdue_tasks=overdue.get(m.user_id, 0),
                        earliest_overdue_date=earliest.get(m.user_id),
                    )
                    for m in members
                ],
            )
        )
    return result


@router.get("/teams/{team_id}", response_model=TeamDetailOut)
async def get_team(
    team_id: int,
    principal: Principal = Depends(require_permission("teams:read")),
    session: AsyncSession = Depends(get_session),
) -> TeamDetailOut:
    team = await session.get(Team, team_id)
    if team is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail="Team not found"
        )
    member_team_ids: set[int] = set()
    if not isinstance(principal, ServicePrincipal):
        member_team_ids = await membership_team_ids(session, principal.user.id)
    if not can_read_team(principal, team, member_team_ids):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN, detail=TEAM_FORBIDDEN_DETAIL
        )
    members = (
        (
            await session.execute(
                select(TeamMembership)
                .where(TeamMembership.team_id == team.id)
                .order_by(TeamMembership.id)
            )
        )
        .scalars()
        .all()
    )
    detail = TeamDetailOut(
        id=team.id,
        name=team.name,
        owner_user_id=team.owner_user_id,
        created_at=team.created_at,
        updated_at=team.updated_at,
        members=[TeamMembershipOut.model_validate(m) for m in members],
    )
    return detail


@router.post(
    "/teams/{team_id}/members",
    response_model=TeamMembershipOut,
    status_code=status.HTTP_201_CREATED,
)
async def add_team_member(
    team_id: int,
    payload: TeamMemberAdd,
    principal: Principal = Depends(require_permission("teams:manage")),
    session: AsyncSession = Depends(get_session),
) -> TeamMembership:
    team = await session.get(Team, team_id)
    if team is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail="Team not found"
        )
    if not can_manage_team_members(principal, team):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail=MEMBER_MANAGEMENT_FORBIDDEN_DETAIL,
        )
    if await session.get(User, payload.user_id) is None:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail="user_id does not exist",
        )
    # D-039 (owner decision 05.12.2026): the project owner stands ABOVE the
    # team hierarchy — they see and manage every team but are never a
    # member of one (TEAM_HIERARCHY.md).
    target_roles = (
        await session.execute(
            select(Role.code)
            .join(UserRole, UserRole.role_id == Role.id)
            .where(UserRole.user_id == payload.user_id)
        )
    ).scalars().all()
    if "owner" in target_roles:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Project owner cannot be a team member",
        )
    membership = TeamMembership(
        team_id=team.id,
        user_id=payload.user_id,
        team_role=payload.team_role,
    )
    session.add(membership)
    try:
        await session.commit()
    except IntegrityError as exc:
        await session.rollback()
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="User is already a member of this team",
        ) from exc
    await session.refresh(membership)
    return membership


@router.delete("/teams/{team_id}/members/{user_id}",
               dependencies=[Depends(require_permission("teams:manage"))])
async def remove_member(
    team_id: int,
    user_id: int,
    principal: Principal = Depends(get_principal),
    session: AsyncSession = Depends(get_session),
) -> dict:
    """Remove a team member. Team owner or project owner only (can_manage_team_members)."""
    from app.services.access import can_manage_team_members, get_user_or_404

    team = (
        await session.execute(select(Team).where(Team.id == team_id))
    ).scalar_one_or_none()
    if team is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Team not found")
    if not can_manage_team_members(principal, team):
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Only the team owner or project owner")
    membership = (
        await session.execute(
            select(TeamMembership).where(
                TeamMembership.team_id == team_id,
                TeamMembership.user_id == user_id,
            )
        )
    ).scalar_one_or_none()
    if membership is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Membership not found")
    if team.owner_user_id == user_id:
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_CONTENT,
            "cannot remove the team owner's membership",
        )
    await session.delete(membership)
    await session.commit()
    return {"team_id": team_id, "removed_user_id": user_id}


@router.patch("/teams/{team_id}/members/{user_id}",
              dependencies=[Depends(require_permission("teams:manage"))])
async def patch_member_role(
    team_id: int,
    user_id: int,
    payload: dict,
    principal: Principal = Depends(get_principal),
    session: AsyncSession = Depends(get_session),
) -> dict:
    """Change a member's team_role (manager/partner). Team owner or project owner."""
    from app.services.access import can_manage_team_members

    team = (
        await session.execute(select(Team).where(Team.id == team_id))
    ).scalar_one_or_none()
    if team is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Team not found")
    if not can_manage_team_members(principal, team):
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Only the team owner or project owner")
    new_role = payload.get("team_role")
    if new_role not in ("manager", "partner"):
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_CONTENT,
            "team_role must be manager or partner",
        )
    membership = (
        await session.execute(
            select(TeamMembership).where(
                TeamMembership.team_id == team_id,
                TeamMembership.user_id == user_id,
            )
        )
    ).scalar_one_or_none()
    if membership is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Membership not found")
    membership.team_role = new_role
    await session.commit()
    return {"team_id": team_id, "user_id": user_id, "team_role": new_role}
