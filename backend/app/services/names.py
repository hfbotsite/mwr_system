"""Shared user-name and team-resolution helpers (D-041).

The display-name chain mirrors «Пользователи и группы»:
display_name → @telegram_username → email → «Участник #id». The @telegram
and email steps are PRIVILEGED: only callers whose principal holds
``users:read`` may pass ``can_see_email=True`` (owner / team_manager).
Other holders of organizational read rights (e.g. partners with
teams:read) must keep ``can_see_email=False`` — an unset display name
must not leak the staff email (D-040 «без ПД», owner request 05.12.2026)."""

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.crm import Team, TeamMembership
from app.models.identity import TelegramAccount, User


async def resolve_user_names(
    session: AsyncSession,
    user_ids: list[int],
    can_see_email: bool = False,
) -> dict[int, str]:
    """Map user_id → display name for the given ids (empty input → {})."""
    ids = sorted({uid for uid in user_ids if uid is not None})
    if not ids:
        return {}
    rows = (
        await session.execute(select(User).where(User.id.in_(ids)))
    ).scalars().all()
    tg_names: dict[int, str] = {}
    if can_see_email:
        acc_rows = (
            await session.execute(
                select(TelegramAccount).where(
                    TelegramAccount.user_id.in_(ids),
                    TelegramAccount.username.is_not(None),
                )
            )
        ).scalars().all()
        for acc in acc_rows:
            tg_names.setdefault(acc.user_id, acc.username)
    names: dict[int, str] = {}
    for u in rows:
        if u.display_name:
            names[u.id] = u.display_name
        elif u.id in tg_names:
            names[u.id] = f"@{tg_names[u.id]}"
        elif can_see_email and u.email:
            names[u.id] = u.email
        else:
            names[u.id] = f"Участник #{u.id}"
    return names


async def resolve_user_teams(
    session: AsyncSession,
    user_ids: list[int],
) -> dict[int, list[tuple[int, str]]]:
    """Map user_id → [(team_id, team name), ...] — current memberships
    ordered by team name (empty input → {})."""
    ids = sorted({uid for uid in user_ids if uid is not None})
    if not ids:
        return {}
    rows = (
        await session.execute(
            select(TeamMembership.user_id, Team.id, Team.name)
            .join(Team, Team.id == TeamMembership.team_id)
            .where(TeamMembership.user_id.in_(ids))
            .order_by(Team.name)
        )
    ).all()
    result: dict[int, list[tuple[int, str]]] = {}
    for uid, tid, name in rows:
        result.setdefault(uid, []).append((tid, name))
    return result

