"""Role reference endpoints."""

from fastapi import APIRouter, Depends
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.db import get_session
from app.models.identity import Role
from app.schemas.identity import RoleOut

# Auth is enforced once on the aggregated /api/v1 router (see router.py).
router = APIRouter()


@router.get("/roles", response_model=list[RoleOut])
async def list_roles(
    session: AsyncSession = Depends(get_session),
) -> list[RoleOut]:
    result = await session.execute(select(Role).order_by(Role.id))
    roles = result.scalars().all()
    return [RoleOut(code=r.code, name_en=r.name_en, name_ru=r.name_ru) for r in roles]
