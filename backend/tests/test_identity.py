"""Identity model + seed tests (ORM level, against the seeded session)."""

import pytest
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError

from app.models.identity import (
    Interest,
    Permission,
    Role,
    TelegramAccount,
    User,
    UserInterest,
    UserRole,
)

EXPECTED_ROLE_CODES = [
    "owner",
    "team_manager",
    "partner",
    "sales_manager",
    "content_manager",
    "analyst",
    "viewer",
]


async def test_seed_exactly_seven_system_roles(session) -> None:
    roles = (await session.execute(select(Role).order_by(Role.id))).scalars().all()
    assert [r.code for r in roles] == EXPECTED_ROLE_CODES
    assert len(roles) == 7
    assert all(r.is_system for r in roles)


async def test_seed_permission_matrix(session) -> None:
    """RBAC matrix (ROLES_AND_PERMISSIONS.md): 23 permissions (D-079 adds ai_pipeline:manage)."""
    roles = {r.code: r for r in (await session.execute(select(Role))).scalars()}
    expected = {
        "owner": {
            "roles:read", "roles:assign", "users:read", "users:write",
            "teams:read", "teams:manage",
            "leads:read", "leads:create", "leads:assign", "leads:delete",
            "funnel:read", "funnel:write",
            "registrations:read", "registrations:verify",
            "links:manage", "countries:read", "countries:manage",
            "notifications:send",
            "content:read", "content:manage", "content:publish",
            "analytics:read",
            "ai_pipeline:manage",  # D-079, owner-only
        },
        "team_manager": {
            "roles:read", "users:read",
            "teams:read", "teams:manage",
            "leads:read", "leads:create", "leads:assign", "leads:delete",
            "funnel:read", "funnel:write",
            "registrations:read", "registrations:verify",
            "links:manage", "countries:read", "notifications:send",
            "analytics:read",
        },
        "partner": {
            "teams:read", "leads:read",
            "funnel:read", "funnel:write",
            "registrations:read",
            "links:manage",
        },
        "sales_manager": {
            "leads:read", "funnel:read", "funnel:write",
            "registrations:read", "registrations:verify",
            "links:manage",
        },
        "analyst": {"funnel:read", "teams:read", "analytics:read"},
        "viewer": {"roles:read", "teams:read"},
        "content_manager": {"roles:read", "content:read", "content:manage", "content:publish"},
    }
    for code, expected_permissions in expected.items():
        assert {p.code for p in roles[code].permissions} == expected_permissions, code
    permissions = {
        code
        for (code,) in (await session.execute(select(Permission.code))).all()
    }
    assert permissions == {
        "roles:read", "roles:assign", "users:read", "users:write",
        "teams:read", "teams:manage",
        "leads:read", "leads:create", "leads:assign", "leads:delete",
        "funnel:read", "funnel:write",
        "registrations:read", "registrations:verify",
        "links:manage", "countries:read", "countries:manage",
        "notifications:send",
        "content:read", "content:manage", "content:publish",
        "analytics:read",
        "ai_pipeline:manage",  # D-079
    }


async def test_user_with_telegram_roles_interests(session) -> None:
    interest = Interest(code="travel_deals", name_en="Travel deals", name_ru="Туры")
    session.add(interest)
    await session.flush()

    user = User(email="u1@example.com", display_name="Test User", locale="ru")
    session.add(user)
    await session.flush()
    session.add(
        TelegramAccount(user_id=user.id, telegram_user_id=111_222_333, username="u1")
    )
    roles = {r.code: r for r in (await session.execute(select(Role))).scalars()}
    session.add(UserRole(user_id=user.id, role_id=roles["owner"].id))
    session.add(UserRole(user_id=user.id, role_id=roles["partner"].id))
    session.add(
        UserInterest(user_id=user.id, interest_id=interest.id, source="mini_app")
    )
    await session.commit()

    # Fresh query (session.get would return the identity-map instance created
    # by flush, whose relationship attributes were never loaded).
    fetched = (
        (await session.execute(select(User).where(User.id == user.id)))
        .scalars()
        .one()
    )
    assert fetched.email == "u1@example.com"
    assert fetched.status == "active"
    assert [acc.telegram_user_id for acc in fetched.telegram_accounts] == [111_222_333]
    assert sorted(r.code for r in fetched.roles) == ["owner", "partner"]
    assert [(i.code, ) for i in fetched.interests] == [("travel_deals",)]


async def test_duplicate_telegram_user_id_raises_integrity_error(session) -> None:
    user_a = User(email="a@example.com")
    user_b = User(email="b@example.com")
    session.add_all([user_a, user_b])
    await session.flush()
    session.add(TelegramAccount(user_id=user_a.id, telegram_user_id=42))
    session.add(TelegramAccount(user_id=user_b.id, telegram_user_id=42))
    with pytest.raises(IntegrityError):
        await session.commit()


async def test_duplicate_email_raises_integrity_error(session) -> None:
    session.add(User(email="dup@example.com"))
    await session.commit()
    session.add(User(email="dup@example.com"))
    with pytest.raises(IntegrityError):
        await session.commit()


async def test_email_is_nullable(session) -> None:
    user = User(display_name="Bot user without email")
    session.add(user)
    await session.commit()
    fetched = await session.get(User, user.id)
    assert fetched.email is None
