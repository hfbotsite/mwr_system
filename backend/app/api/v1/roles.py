"""Role reference endpoints."""

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.auth import require_permission
from app.core.db import get_session
from app.models.identity import Role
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
    result = await session.execute(select(Role).order_by(Role.id))
    roles = result.scalars().all()
    return [RoleOut(code=r.code, name_en=r.name_en, name_ru=r.name_ru) for r in roles]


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
