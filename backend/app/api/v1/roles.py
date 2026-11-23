"""Role reference endpoints."""

from fastapi import APIRouter, Depends
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.auth import require_permission
from app.core.db import get_session
from app.models.identity import Role
from app.schemas.identity import RoleOut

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
