"""Team management endpoints (CRM module, MVP-002).

Access model (TEAM_HIERARCHY.md): the project owner (owner role) sees and
manages everything; a team is created by its owning user; only the team's
owning user or the project owner may change team composition.
"""

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.auth import Principal, ServicePrincipal, require_permission
from app.core.db import get_session
from app.models.crm import Team, TeamMembership
from app.models.identity import User
from app.schemas.crm import (
    TeamCreate,
    TeamDetailOut,
    TeamMemberAdd,
    TeamMembershipOut,
    TeamOut,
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
    principal: Principal = Depends(require_permission("teams:read")),
    session: AsyncSession = Depends(get_session),
) -> list[Team]:
    team_ids = await visible_team_ids(principal, session)
    stmt = select(Team).order_by(Team.id)
    if team_ids is not None:
        if not team_ids:
            return []
        stmt = stmt.where(Team.id.in_(team_ids))
    return list((await session.execute(stmt)).scalars().all())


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
