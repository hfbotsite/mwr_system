"""Seed reconcile: role_permissions converges to the declared matrix."""

from sqlalchemy import and_, delete, select

from app.models.identity import Permission, Role, role_permissions
from app.models.seed import seed_identity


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

    # 1) Inject a pair that is NOT in the declared matrix (viewer+roles:read).
    await session.execute(
        role_permissions.insert().values(
            role_id=roles["viewer"].id, permission_id=permissions["roles:read"].id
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
    assert matrix["viewer"] == set()
    assert matrix["owner"] == {"roles:read", "users:read", "users:write"}
    assert matrix["team_manager"] == {"users:read", "roles:read"}


async def test_seed_is_idempotent(session) -> None:
    await seed_identity(session)
    await seed_identity(session)
    matrix = await _load_matrix(session)
    assert matrix["owner"] == {"roles:read", "users:read", "users:write"}
    permissions = {
        code
        for (code,) in (await session.execute(select(Permission.code))).all()
    }
    assert permissions == {"roles:read", "users:read", "users:write"}
