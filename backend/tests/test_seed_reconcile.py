"""Seed reconcile: role_permissions converges to the declared matrix (v7)."""

from sqlalchemy import and_, delete, select

from app.models.crm import FunnelStage
from app.models.identity import Permission, Role, role_permissions
from app.models.seed import FUNNEL_STAGES, PERMISSIONS, seed_identity

EXPECTED_MATRIX: dict[str, set[str]] = {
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


async def _load_matrix(session) -> dict[str, set[str]]:
    roles = {
        code: perms
        for code, perms in (
            (role.code, {p.code for p in role.permissions})
            for role in (await session.execute(select(Role))).scalars()
        )
    }
    return roles


async def test_reconcile_removes_stale_pair_and_restores_missing(session) -> None:
    roles = {
        r.code: r for r in (await session.execute(select(Role))).scalars().all()
    }
    permissions = {
        p.code: p for p in (await session.execute(select(Permission))).scalars().all()
    }

    # 1) Inject a pair that is NOT in the declared matrix
    #    (viewer must not gain users:read).
    await session.execute(
        role_permissions.insert().values(
            role_id=roles["viewer"].id, permission_id=permissions["users:read"].id
        )
    )
    # 2) Remove a pair that IS in the matrix (owner loses users:write).
    await session.execute(
        delete(role_permissions).where(
            and_(
                role_permissions.c.role_id == roles["owner"].id,
                role_permissions.c.permission_id == permissions["users:write"].id,
            )
        )
    )
    await session.commit()

    await seed_identity(session)

    matrix = await _load_matrix(session)
    assert matrix["viewer"] == EXPECTED_MATRIX["viewer"]
    assert matrix["owner"] == EXPECTED_MATRIX["owner"]
    assert matrix["team_manager"] == EXPECTED_MATRIX["team_manager"]


async def test_seed_is_idempotent(session) -> None:
    await seed_identity(session)
    await seed_identity(session)
    matrix = await _load_matrix(session)
    for role_code, expected_permissions in EXPECTED_MATRIX.items():
        assert matrix[role_code] == expected_permissions, role_code
    permissions = {
        code
        for (code,) in (await session.execute(select(Permission.code))).all()
    }
    assert permissions == set(PERMISSIONS)
    assert len(PERMISSIONS) == 23  # + ai_pipeline:manage (D-079)


async def test_matrix_pair_counts_match_documentation(session) -> None:
    """Per-role grant counts fixed by ROLES_AND_PERMISSIONS.md (matrix v7,
    D-071 + ai_pipeline:manage for the owner (D-079): 60 grants
    across 7 roles."""
    matrix = await _load_matrix(session)
    counts = {code: len(perms) for code, perms in sorted(matrix.items())}
    assert counts == {
        "analyst": 3,
        "content_manager": 4,
        "owner": 23,
        "partner": 6,
        "sales_manager": 6,
        "team_manager": 16,
        "viewer": 2,
    }
    assert sum(counts.values()) == 60


async def test_funnel_stages_seeded_8_plus_9(session) -> None:
    """Reference data: customer funnel 8 stages (D-074), partner 9 (ТЗ §4.6–§4.7)."""
    stages = (
        (await session.execute(select(FunnelStage))).scalars().all()
    )
    assert len(stages) == len(FUNNEL_STAGES) == 17
    customer = sorted(
        (s for s in stages if s.funnel_type == "customer"),
        key=lambda s: s.position,
    )
    partner = sorted(
        (s for s in stages if s.funnel_type == "partner"),
        key=lambda s: s.position,
    )
    assert [s.code for s in customer] == [
        "visitor", "subscriber", "travel_interested",
        "membership_interested", "registration_pending",
        "registered", "retained_customer", "mwr_ambassador",
    ]
    assert [s.code for s in partner] == [
        "income_interested", "business_interested", "qualified_partner_lead",
        "consultation_requested", "business_presentation", "registration_pending",
        "registered_partner", "partner_onboarding", "active_partner",
    ]
    assert [s.position for s in customer] == list(range(1, 9))
    assert [s.position for s in partner] == list(range(1, 10))
    # Canonical RU names (BUSINESS_REQUIREMENTS §2–§3; D-074).
    assert customer[0].name_ru == "Посетитель"
    assert customer[1].name_ru == "Подписчик канала"
    assert customer[-2].name_ru == "Удержанный клиент"
    assert customer[-1].name_ru == "Амбассадор MWR"
    assert partner[2].name_en == "Qualified Partner Lead"
    assert partner[2].name_ru == "Квалифицированный лид-партнёр"
