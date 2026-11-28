"""CRM row-level access scoping (server-side enforcement, MVP-002).

Permission checks (``require_permission``) decide WHETHER a role may call an
endpoint at all; this module decides WHICH rows it may touch. All checks run
on the server (AGENTS.md invariant 9) — hiding UI elements is never the
security mechanism.

Scoping rules (ROLES_AND_PERMISSIONS.md, MVP-002):

* service principal / project owner — unrestricted;
* team_manager — teams he owns or manages (``team_role='manager'``
  membership); for a target user: user of a managed team (membership holder
  OR the team's ``owner_user_id``) OR owner of a lead assigned to a user of
  a managed team;
* partner / sales_manager — target users who have a lead assigned to the
  principal (``Lead.assigned_user_id == principal.user.id``);
* analyst / viewer / content_manager — no per-user CRM access. In particular
  ``analyst`` may use ``funnel:read`` ONLY for the stage reference; reading a
  specific user's stage history is personal data and is denied here (403).

A principal holding several project roles gets the UNION of the role
conditions (any role that grants access is sufficient) — review MVP-002a.
"""

from typing import Optional

from fastapi import HTTPException, status
from sqlalchemy import false, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.auth import Principal, ServicePrincipal
from app.models.crm import Lead, Team, TeamMembership
from app.models.identity import User

FORBIDDEN_DETAIL = "Access to this user's CRM data is denied"
TEAM_FORBIDDEN_DETAIL = "Access to this team is denied"


def user_role_codes(principal: Principal) -> set[str]:
    if isinstance(principal, ServicePrincipal):
        return set()
    return {role.code for role in principal.user.roles}


async def owned_team_ids(session: AsyncSession, user_id: int) -> set[int]:
    """Teams the user owns (teams.owner_user_id)."""
    rows = await session.execute(select(Team.id).where(Team.owner_user_id == user_id))
    return set(rows.scalars().all())


async def managed_team_ids(session: AsyncSession, user_id: int) -> set[int]:
    """Teams the user manages: teams he owns plus teams where he holds a
    manager membership (team_memberships.team_role == 'manager')."""
    rows = await session.execute(
        select(TeamMembership.team_id).where(
            TeamMembership.user_id == user_id,
            TeamMembership.team_role == "manager",
        )
    )
    member_ids = set(rows.scalars().all())
    return member_ids | await owned_team_ids(session, user_id)


async def membership_team_ids(session: AsyncSession, user_id: int) -> set[int]:
    """Teams where the user holds any membership."""
    rows = await session.execute(
        select(TeamMembership.team_id).where(TeamMembership.user_id == user_id)
    )
    return set(rows.scalars().all())


async def managed_member_user_ids(
    session: AsyncSession, team_ids: set[int]
) -> set[int]:
    """All users holding any membership in the given teams."""
    if not team_ids:
        return set()
    rows = await session.execute(
        select(TeamMembership.user_id).where(
            TeamMembership.team_id.in_(team_ids)
        )
    )
    return set(rows.scalars().all())


async def managed_team_user_ids(
    session: AsyncSession, team_ids: set[int]
) -> set[int]:
    """All users belonging to the given teams: membership holders PLUS the
    teams' owning users (review MVP-002a — a team owner without a membership
    row is part of the team manager's scope)."""
    if not team_ids:
        return set()
    members = await managed_member_user_ids(session, team_ids)
    rows = await session.execute(
        select(Team.owner_user_id).where(
            Team.id.in_(team_ids), Team.owner_user_id.is_not(None)
        )
    )
    return members | set(rows.scalars().all())


async def visible_team_ids(
    principal: Principal, session: AsyncSession
) -> Optional[set[int]]:
    """Team ids the principal may list/read; ``None`` means unrestricted.

    owner (project role) → all teams; team_manager → teams he manages;
    everyone else → teams he is a member of (normally an empty set).
    """
    if isinstance(principal, ServicePrincipal):
        return None
    roles = user_role_codes(principal)
    if "owner" in roles:
        return None
    if "team_manager" in roles:
        return await managed_team_ids(session, principal.user.id)
    return await membership_team_ids(session, principal.user.id) | (
        await owned_team_ids(session, principal.user.id)
    )


async def ensure_user_access(
    principal: Principal, session: AsyncSession, user_id: int
) -> None:
    """Raise 403 unless the principal may act on the target user's CRM data.

    Applies to every per-user read AND write (stage history is personal
    data for every role, including analyst). With several project roles the
    conditions are UNIONed: any single role granting access is sufficient
    (review MVP-002a — the team_manager branch no longer short-circuits
    with a 403 before partner/sales_manager conditions are evaluated).
    """
    if isinstance(principal, ServicePrincipal):
        return
    roles = user_role_codes(principal)
    if "owner" in roles:
        return

    allowed = False

    if "team_manager" in roles:
        team_ids = await managed_team_ids(session, principal.user.id)
        team_users = await managed_team_user_ids(session, team_ids)
        if user_id in team_users:
            allowed = True
        elif team_users:
            lead_exists = await session.execute(
                select(Lead.id)
                .where(
                    Lead.user_id == user_id,
                    Lead.assigned_user_id.in_(team_users),
                )
                .limit(1)
            )
            if lead_exists.scalar_one_or_none() is not None:
                allowed = True

    if not allowed and ("partner" in roles or "sales_manager" in roles):
        lead_exists = await session.execute(
            select(Lead.id)
            .where(
                Lead.user_id == user_id,
                Lead.assigned_user_id == principal.user.id,
            )
            .limit(1)
        )
        if lead_exists.scalar_one_or_none() is not None:
            allowed = True

    if not allowed:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN, detail=FORBIDDEN_DETAIL
        )


async def lead_scope_conditions(
    principal: Principal, session: AsyncSession
) -> Optional[list]:
    """WHERE conditions limiting GET /leads; ``None`` means unrestricted.

    team_manager sees leads of users of his teams (members or the team's
    owner) and leads assigned to them; partner/sales_manager see leads
    assigned to themselves. The returned conditions are combined with OR by
    the caller (review MVP-002a): with a mixed role (e.g. team_manager +
    partner) a lead visible to ANY of the roles is listed. Roles without
    leads scoping (and no managed team / assignments) see no rows at all.
    """
    if isinstance(principal, ServicePrincipal):
        return None
    roles = user_role_codes(principal)
    if "owner" in roles:
        return None

    conditions = []
    if "team_manager" in roles:
        team_ids = await managed_team_ids(session, principal.user.id)
        team_users = await managed_team_user_ids(session, team_ids)
        if team_users:
            conditions.append(
                or_(
                    Lead.user_id.in_(team_users),
                    Lead.assigned_user_id.in_(team_users),
                )
            )
    if "partner" in roles or "sales_manager" in roles:
        conditions.append(Lead.assigned_user_id == principal.user.id)

    if not conditions:
        conditions.append(false())  # no visible leads for this role mix
    return conditions


def can_manage_team_members(principal: Principal, team: Team) -> bool:
    """Only the project owner (owner role) or the team's owning user may
    change team composition (service principals are trusted)."""
    if isinstance(principal, ServicePrincipal):
        return True
    if "owner" in user_role_codes(principal):
        return True
    return team.owner_user_id == principal.user.id


def can_read_team(principal: Principal, team: Team, member_team_ids: set[int]) -> bool:
    """Project owner, the team's owning user, or any member of the team."""
    if isinstance(principal, ServicePrincipal):
        return True
    if "owner" in user_role_codes(principal):
        return True
    if team.owner_user_id == principal.user.id:
        return True
    return team.id in member_team_ids


async def get_user_or_404(session: AsyncSession, user_id: int) -> User:
    user = await session.get(User, user_id)
    if user is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail="User not found"
        )
    return user


async def visible_user_ids(
    principal: Principal, session: AsyncSession
) -> Optional[set[int]]:
    """User ids whose PROFILES the principal may see with ``users:read``;
    ``None`` means unrestricted (all users).

    D-018 interim rule (MVP-007): owner → all users; team_manager → users
    of his managed teams only (privacy-conservative default, Web Admin);
    other roles never hold ``users:read``. The final owner decision on
    D-018 stays pending (DECISION_LOG).
    """
    if isinstance(principal, ServicePrincipal):
        return None
    roles = user_role_codes(principal)
    if "owner" in roles:
        return None
    if "team_manager" in roles:
        return await managed_team_user_ids(
            session, await managed_team_ids(session, principal.user.id)
        )
    return set()


async def ensure_user_profile_access(
    principal: Principal, session: AsyncSession, user_id: int
) -> None:
    """403 unless the principal may read this user's PROFILE (users:read).

    Same D-018 interim scoping as :func:`visible_user_ids`, for single-user
    endpoints (GET /users/{id}, /users/{id}/full).
    """
    if isinstance(principal, ServicePrincipal):
        return
    roles = user_role_codes(principal)
    if "owner" in roles:
        return
    if "team_manager" in roles:
        team_users = await managed_team_user_ids(
            session, await managed_team_ids(session, principal.user.id)
        )
        if user_id in team_users:
            return
    raise HTTPException(
        status_code=status.HTTP_403_FORBIDDEN, detail=FORBIDDEN_DETAIL
    )


async def crm_visible_user_ids(
    principal: Principal, session: AsyncSession
) -> Optional[set[int]]:
    """User ids whose CRM AGGREGATES (funnel/retention/overview counts) the
    principal may see; ``None`` = unrestricted (owner/service/analyst —
    aggregated global numbers without per-user detail).

    team_manager → managed team users ∪ users whose leads are assigned to
    managed team members (the lead-based CRM visibility from
    ensure_user_access, lifted to aggregate level)."""
    if isinstance(principal, ServicePrincipal):
        return None
    roles = user_role_codes(principal)
    if "owner" in roles or "analyst" in roles:
        return None
    ids: set[int] = set()
    if "team_manager" in roles:
        team_users = await managed_team_user_ids(
            session, await managed_team_ids(session, principal.user.id)
        )
        ids |= team_users
        # Lead-based CRM visibility (mirrors ensure_user_access): users whose
        # leads are assigned to managed team members are part of the TM's
        # aggregates (review MVP-012 — retention was missing this branch).
        rows = await session.execute(
            select(Lead.user_id).where(
                Lead.assigned_user_id.in_(team_users),
                Lead.user_id.is_not(None),
            )
        )
        ids |= set(rows.scalars().all())
    if "partner" in roles or "sales_manager" in roles:
        rows = await session.execute(
            select(Lead.user_id).where(
                Lead.assigned_user_id == principal.user.id,
                Lead.user_id.is_not(None),
            )
        )
        ids |= set(rows.scalars().all())
    return ids
