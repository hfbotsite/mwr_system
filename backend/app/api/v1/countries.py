"""Countries reference endpoints (MVP-004, D-004).

Business rules: COUNTRY_MANAGEMENT.md (ТЗ §4.3). The launch geography is
owner-approved (D-004) and seeded as 'approved_for_promotion'; the owner
manages statuses manually. Reading requires ``countries:read``
(owner / team_manager); writing requires ``countries:manage`` (owner).
"""

from typing import Optional

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.auth import Principal, require_permission
from app.core.db import get_session
from app.models.geo import Country
from app.schemas.geo import CountryCreate, CountryOut, PromotionStatus, CountryUpdate

router = APIRouter()

UNKNOWN_COUNTRY_DETAIL = "Country not found"


async def get_country_or_404(session: AsyncSession, country_id: int) -> Country:
    country = await session.get(Country, country_id)
    if country is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail=UNKNOWN_COUNTRY_DETAIL
        )
    return country


@router.get("/countries", response_model=list[CountryOut])
async def list_countries(
    promotion_status: Optional[PromotionStatus] = None,
    principal: Principal = Depends(require_permission("countries:read")),
    session: AsyncSession = Depends(get_session),
) -> list[Country]:
    stmt = select(Country).order_by(Country.name_en)
    if promotion_status is not None:
        stmt = stmt.where(Country.promotion_status == promotion_status)
    return list((await session.execute(stmt)).scalars().all())


@router.post(
    "/countries",
    response_model=CountryOut,
    status_code=status.HTTP_201_CREATED,
)
async def create_country(
    payload: CountryCreate,
    principal: Principal = Depends(require_permission("countries:manage")),
    session: AsyncSession = Depends(get_session),
) -> Country:
    country = Country(**payload.model_dump())
    session.add(country)
    try:
        await session.commit()
    except IntegrityError as exc:
        await session.rollback()
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Country with this code already exists",
        ) from exc
    await session.refresh(country)
    return country


@router.patch("/countries/{country_id}", response_model=CountryOut)
async def update_country(
    country_id: int,
    payload: CountryUpdate,
    principal: Principal = Depends(require_permission("countries:manage")),
    session: AsyncSession = Depends(get_session),
) -> Country:
    country = await get_country_or_404(session, country_id)
    for field, value in payload.model_dump(exclude_unset=True).items():
        setattr(country, field, value)
    await session.commit()
    await session.refresh(country)
    return country
