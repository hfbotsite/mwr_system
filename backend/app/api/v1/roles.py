"""Role reference endpoints."""

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.auth import require_permission
from app.core.db import get_session
from app.models.identity import Role, UserRole, UserRole
from app.models.identity import Permission, Role, UserRole
from app.schemas.identity import RoleCreate, RoleOut, RolePatch
from app.services.identity import OWNER_ROLE_CODE

router = APIRouter()


@router.get(
    "/roles",
    response_model=list[RoleOut],
    dependencies=[Depends(require_permission("roles:read"))],
)
async def list_roles(
    session: AsyncSession = Depends(get_session),
) -> list[RoleOut]:
    result = await session.execute(
        select(Role, func.count(UserRole.user_id))
        .outerjoin(UserRole, UserRole.role_id == Role.id)
        .group_by(Role.id)
        .order_by(Role.id)
    )
    return [
        RoleOut(
            code=r.code,
            name_en=r.name_en,
            name_ru=r.name_ru,
            is_system=r.is_system,
            users_count=count,
            permissions=[p.code for p in r.permissions],
        )
        for r, count in result.all()
    ]


@router.post(
    "/roles",
    response_model=RoleOut,
    status_code=201,
    dependencies=[Depends(require_permission("roles:assign"))],
)
async def create_role(
    payload: RoleCreate,
    session: AsyncSession = Depends(get_session),
) -> RoleOut:
    """Create a role — an organizational group or a system role, with an
    optional permission set (owner request 01.12.2026, D-032)."""
    known = {
        c
        for (c,) in (
            await session.execute(select(Permission.code))
        ).all()
    }
    unknown = set(payload.permissions) - known
    if unknown:
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_CONTENT,
            f"Unknown permissions: {sorted(unknown)}",
        )
    perms = (
        await session.execute(
            select(Permission).where(Permission.code.in_(payload.permissions))
        )
    ).scalars().all()
    role = Role(
        code=payload.code,
        name_en=payload.name_en,
        name_ru=payload.name_ru,
        is_system=payload.is_system,
        permissions=perms,
    )
    session.add(role)
    try:
        await session.commit()
    except Exception:
        await session.rollback()
        raise HTTPException(
            status.HTTP_409_CONFLICT, "Role with this code already exists"
        )
    # The response carries the stored state, not schema defaults (the
    # session keeps attributes after commit: expire_on_commit=False).
    return RoleOut(
        code=role.code,
        name_en=role.name_en,
        name_ru=role.name_ru,
        is_system=role.is_system,
        permissions=[p.code for p in role.permissions],
    )


# The owner role guarantees access to the system: it can be neither deleted
# nor stripped of a permission it holds (D-032). Without ``roles:assign`` on
# it no user could restore the matrix through the API (only the service
# principal or a matrix migration would).
OWNER_ROLE_PERMISSIONS_LOCKED = (
    "С роли владельца нельзя снять права — она обеспечивает доступ к системе"
)
OWNER_ROLE_DELETE_LOCKED = (
    "Роль владельца удалить нельзя — она обеспечивает доступ к системе"
)


@router.patch(
    "/roles/{role_code}",
    response_model=RoleOut,
    dependencies=[Depends(require_permission("roles:assign"))],
)
async def patch_role(
    role_code: str,
    payload: RolePatch,
    session: AsyncSession = Depends(get_session),
) -> RoleOut:
    """Update a role — names and permission set; custom groups and system
    roles alike (owner request 01.12.2026, D-032).

    Protected: the ``owner`` role may not lose a permission it holds
    (409). Renaming it, or a set that keeps every held permission, is fine.
    """
    role = (
        await session.execute(select(Role).where(Role.code == role_code))
    ).scalar_one_or_none()
    if role is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Role not found")
    known = {
        c
        for (c,) in (
            await session.execute(select(Permission.code))
        ).all()
    }
    unknown = set(payload.permissions) - known
    if unknown:
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_CONTENT,
            f"Unknown permissions: {sorted(unknown)}",
        )
    if role.code == OWNER_ROLE_CODE:
        removed = {p.code for p in role.permissions} - set(payload.permissions)
        if removed:
            raise HTTPException(
                status.HTTP_409_CONFLICT, OWNER_ROLE_PERMISSIONS_LOCKED
            )
    role.name_ru = payload.name_ru
    role.name_en = payload.name_en
    perms = (
        await session.execute(
            select(Permission).where(Permission.code.in_(payload.permissions))
        )
    ).scalars().all()
    role.permissions = list(perms)
    await session.commit()
    # The response carries the stored state, not schema defaults (the
    # session keeps attributes after commit: expire_on_commit=False).
    return RoleOut(
        code=role.code,
        name_en=role.name_en,
        name_ru=role.name_ru,
        is_system=role.is_system,
        permissions=[p.code for p in role.permissions],
    )


@router.get(
    "/permissions",
    response_model=list[str],
    dependencies=[Depends(require_permission("roles:read"))],
)
async def list_permissions(
    session: AsyncSession = Depends(get_session),
) -> list[str]:
    result = await session.execute(select(Permission.code).order_by(Permission.code))
    return [code for (code,) in result.all()]


@router.delete(
    "/roles/{role_code}",
    dependencies=[Depends(require_permission("roles:assign"))],
)
async def delete_role(
    role_code: str,
    session: AsyncSession = Depends(get_session),
) -> dict:
    """Delete a role that is not assigned to users — custom groups and
    system roles alike (owner request 01.12.2026, D-032). Protected: the
    owner role (system access) and roles assigned to users."""
    role = (
        await session.execute(select(Role).where(Role.code == role_code))
    ).scalar_one_or_none()
    if role is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Role not found")
    if role.code == OWNER_ROLE_CODE:
        raise HTTPException(status.HTTP_409_CONFLICT, OWNER_ROLE_DELETE_LOCKED)
    assigned = (
        await session.execute(
            select(UserRole).where(UserRole.role_id == role.id).limit(1)
        )
    ).scalar_one_or_none()
    if assigned is not None:
        raise HTTPException(
            status.HTTP_409_CONFLICT,
            "Роль назначена пользователям — сначала снимите её",
        )
    await session.delete(role)
    await session.commit()
    return {"deleted": role_code}
