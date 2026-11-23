"""Funnel reference + append-only stage history endpoints (MVP-002).

The stage reference (funnel_stages) is seeded from BUSINESS_REQUIREMENTS
§2–§3: customer — 10 stages, partner — 9. Stage history is append-only
(AGENTS.md invariant / DATABASE_DESIGN §1.3): there are deliberately NO
UPDATE/DELETE endpoints (wrong entries are corrected by a new record).
Reading a specific user's history is personal data: analyst/viewer/
content_manager are denied by the access scoping even though they may hold
funnel:read for the reference (ROLES_AND_PERMISSIONS.md, PII limitation).
"""

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.auth import Principal, ServicePrincipal, require_permission
from app.core.db import get_session
from app.models.crm import FunnelStage, UserFunnelStageHistory
from app.schemas.crm import StageAppendIn, StageHistoryOut, StageOut
from app.services.access import ensure_user_access, get_user_or_404

router = APIRouter()

UNKNOWN_FUNNEL_DETAIL = "Unknown funnel type"
UNKNOWN_STAGE_DETAIL = "Unknown stage code for the given funnel type"


async def _funnel_type_exists(session: AsyncSession, funnel_type: str) -> bool:
    row = await session.execute(
        select(FunnelStage.id)
        .where(FunnelStage.funnel_type == funnel_type)
        .limit(1)
    )
    return row.scalar_one_or_none() is not None


@router.get(
    "/funnels/{funnel_type}/stages",
    response_model=list[StageOut],
)
async def list_funnel_stages(
    funnel_type: str,
    principal: Principal = Depends(require_permission("funnel:read")),
    session: AsyncSession = Depends(get_session),
) -> list[FunnelStage]:
    if not await _funnel_type_exists(session, funnel_type):
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail=UNKNOWN_FUNNEL_DETAIL
        )
    stmt = (
        select(FunnelStage)
        .where(FunnelStage.funnel_type == funnel_type)
        .order_by(FunnelStage.position, FunnelStage.id)
    )
    return list((await session.execute(stmt)).scalars().all())


@router.post(
    "/users/{user_id}/funnel/{funnel_type}/stages",
    response_model=StageHistoryOut,
    status_code=status.HTTP_201_CREATED,
)
async def append_funnel_stage(
    user_id: int,
    funnel_type: str,
    payload: StageAppendIn,
    principal: Principal = Depends(require_permission("funnel:write")),
    session: AsyncSession = Depends(get_session),
) -> UserFunnelStageHistory:
    if not await _funnel_type_exists(session, funnel_type):
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail=UNKNOWN_FUNNEL_DETAIL
        )
    stage = (
        await session.execute(
            select(FunnelStage).where(
                FunnelStage.funnel_type == funnel_type,
                FunnelStage.code == payload.stage_code,
            )
        )
    ).scalar_one_or_none()
    if stage is None:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail=UNKNOWN_STAGE_DETAIL,
        )
    await get_user_or_404(session, user_id)
    await ensure_user_access(principal, session, user_id)

    changed_by = (
        None if isinstance(principal, ServicePrincipal) else principal.user.id
    )
    record = UserFunnelStageHistory(
        user_id=user_id,
        funnel_type=funnel_type,
        stage_code=payload.stage_code,
        note=payload.note,
        changed_by=changed_by,
    )
    session.add(record)
    try:
        await session.commit()
    except IntegrityError as exc:
        await session.rollback()
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Stage record violates a database constraint",
        ) from exc
    await session.refresh(record)
    return record


@router.get(
    "/users/{user_id}/funnel/{funnel_type}",
    response_model=list[StageHistoryOut],
)
async def get_funnel_history(
    user_id: int,
    funnel_type: str,
    principal: Principal = Depends(require_permission("funnel:read")),
    session: AsyncSession = Depends(get_session),
) -> list[UserFunnelStageHistory]:
    if not await _funnel_type_exists(session, funnel_type):
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail=UNKNOWN_FUNNEL_DETAIL
        )
    await get_user_or_404(session, user_id)
    await ensure_user_access(principal, session, user_id)

    stmt = (
        select(UserFunnelStageHistory)
        .where(
            UserFunnelStageHistory.user_id == user_id,
            UserFunnelStageHistory.funnel_type == funnel_type,
        )
        .order_by(UserFunnelStageHistory.entered_at, UserFunnelStageHistory.id)
    )
    return list((await session.execute(stmt)).scalars().all())
