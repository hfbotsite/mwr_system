"""Role reference endpoints."""

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.auth import require_permission
from app.core.db import get_session
from app.models.identity import Role, UserRole, UserRole
from app.schemas.identity import RoleCreate, RoleOut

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
    """Create an organizational role/group (owner request 01.12.2026).

    New roles carry NO permissions — they are organizational groups for
    grouping users; permission-bearing roles come from the RBAC matrix
    (seed, is_system=True)."""
    role = Role(
        code=payload.code,
        name_en=payload.name_en,
        name_ru=payload.name_ru,
        is_system=False,
    )
    session.add(role)
    try:
        await session.commit()
    except Exception:
        await session.rollback()
        raise HTTPException(
            status.HTTP_409_CONFLICT, "Role with this code already exists"
        )
    await session.refresh(role)
    return RoleOut(code=role.code, name_en=role.name_en, name_ru=role.name_ru)


@router.delete(
    "/roles/{role_code}",
    dependencies=[Depends(require_permission("roles:assign"))],
)
async def delete_role(
    role_code: str,
    session: AsyncSession = Depends(get_session),
) -> dict:
    """Delete a custom (non-system) organizational group. System roles of
    the RBAC matrix and roles assigned to users are protected."""
    role = (
        await session.execute(select(Role).where(Role.code == role_code))
    ).scalar_one_or_none()
    if role is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Role not found")
    if role.is_system:
        raise HTTPException(
            status.HTTP_409_CONFLICT,
            "Системную роль RBAC-матрицы удалить нельзя",
        )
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
