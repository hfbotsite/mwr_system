"""Lead endpoints (CRM module, MVP-002).

Business rules (LEAD_MANAGEMENT.md; BUSINESS_REQUIREMENTS §4, ТЗ §4.8):

* Personal leads belong to a specific partner — ``assigned_user_id`` is
  mandatory at creation and they are never reassigned through this API.
* Central leads start in the shared pool (no assignee) and are distributed
  manually in MVP-002 (automated rules are a future task,
  LEAD_DISTRIBUTION.md).
* Assignees must hold the partner or sales_manager role. A team_manager may
  assign only to members of his own teams; the project owner may assign to
  anyone.
"""

from datetime import datetime, timezone
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy import or_, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.auth import Principal, ServicePrincipal, require_permission
from app.core.db import get_session
from app.models.crm import Lead
from app.models.identity import User
from app.schemas.crm import LeadAssign, LeadCreate, LeadOut, LeadType
from app.services.access import (
    lead_scope_conditions,
    managed_member_user_ids,
    managed_team_ids,
    user_role_codes,
)

router = APIRouter()

PERSONAL_NO_ASSIGNEE_DETAIL = (
    "personal leads require assigned_user_id (TZ 4.8)"
)
PERSONAL_REASSIGN_DETAIL = (
    "personal leads are not reassigned (TZ 4.8)"
)
ASSIGNEE_ROLE_DETAIL = (
    "assigned_user_id must have the partner or sales_manager role"
)
ASSIGNEE_SCOPE_DETAIL = (
    "Assignee must be a member of your teams"
)
UNKNOWN_USER_DETAIL = "user_id does not exist"
ASSIGNEE_ROLES = ("partner", "sales_manager")


async def _validate_assignee(session: AsyncSession, user_id: int) -> None:
    """Assignee must be an existing user with partner/sales_manager role."""
    user = await session.get(User, user_id)
    if user is None:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail=UNKNOWN_USER_DETAIL,
        )
    roles = {role.code for role in user.roles}
    if not set(ASSIGNEE_ROLES) & roles:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail=ASSIGNEE_ROLE_DETAIL,
        )


@router.post(
    "/leads",
    response_model=LeadOut,
    status_code=status.HTTP_201_CREATED,
)
async def create_lead(
    payload: LeadCreate,
    principal: Principal = Depends(require_permission("leads:create")),
    session: AsyncSession = Depends(get_session),
) -> Lead:
    if payload.type == "personal" and payload.assigned_user_id is None:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail=PERSONAL_NO_ASSIGNEE_DETAIL,
        )
    if payload.user_id is not None and await session.get(User, payload.user_id) is None:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail=UNKNOWN_USER_DETAIL,
        )
    if payload.assigned_user_id is not None:
        await _validate_assignee(session, payload.assigned_user_id)

    created_by = (
        None if isinstance(principal, ServicePrincipal) else principal.user.id
    )
    lead = Lead(
        type=payload.type,
        user_id=payload.user_id,
        assigned_user_id=payload.assigned_user_id,
        created_by=created_by,
    )
    session.add(lead)
    try:
        await session.commit()
    except IntegrityError as exc:
        await session.rollback()
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Lead violates a database constraint",
        ) from exc
    await session.refresh(lead)
    return lead


@router.get("/leads", response_model=list[LeadOut])
async def list_leads(
    type: Optional[LeadType] = None,
    principal: Principal = Depends(require_permission("leads:read")),
    session: AsyncSession = Depends(get_session),
) -> list[Lead]:
    conditions = await lead_scope_conditions(principal, session)
    stmt = select(Lead).order_by(Lead.id)
    if conditions is not None:
        # OR (review MVP-002a): a mixed-role principal (e.g. team_manager +
        # partner) sees leads matching ANY of its role conditions.
        stmt = stmt.where(or_(*conditions))
    if type is not None:
        stmt = stmt.where(Lead.type == type)
    return list((await session.execute(stmt)).scalars().all())


@router.post("/leads/{lead_id}/assign", response_model=LeadOut)
async def assign_lead(
    lead_id: int,
    payload: LeadAssign,
    principal: Principal = Depends(require_permission("leads:assign")),
    session: AsyncSession = Depends(get_session),
) -> Lead:
    lead = await session.get(Lead, lead_id)
    if lead is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail="Lead not found"
        )
    if lead.type != "central":
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail=PERSONAL_REASSIGN_DETAIL,
        )
    await _validate_assignee(session, payload.user_id)

    if not isinstance(principal, ServicePrincipal) and (
        "owner" not in user_role_codes(principal)
    ):
        # team_manager (the only other role with leads:assign): restricted
        # to members of his own teams.
        team_ids = await managed_team_ids(session, principal.user.id)
        members = await managed_member_user_ids(session, team_ids)
        if payload.user_id not in members:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                detail=ASSIGNEE_SCOPE_DETAIL,
            )

    lead.assigned_user_id = payload.user_id
    lead.assigned_at = datetime.now(timezone.utc)
    await session.commit()
    await session.refresh(lead)
    return lead
