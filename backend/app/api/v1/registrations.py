"""Registration verification endpoints (MVP-003).

Business rules: REGISTRATION_VERIFICATION.md (ТЗ §4.9), tracked dates
BUSINESS_REQUIREMENTS §2 / ТЗ §4.6, consultations and mentor assignments
(ТЗ §4.7).

* Verification records are append-only: POST appends, GET reads; there are
  deliberately NO UPDATE/DELETE endpoints — a wrong status is corrected by
  a new record. The current status is the latest record by (created_at, id).
* ``referral_link`` is accepted ONLY together with status='link_sent'
  (422 otherwise).
* Registration confirmation and active-membership confirmation are MANUAL
  operations of a responsible manager (AGENTS.md invariant 8) — the API
  never confirms anything by itself.
* Permissions: verify = registrations:verify (owner / team_manager /
  sales_manager, scoped); read = registrations:read (also partner, own
  users). Consultations ride the funnel permissions (write/read), mentor
  endpoints ride teams:manage / teams:read — row scoping is always
  ``ensure_user_access`` (server-side, AGENTS.md invariant 9).
"""

from datetime import datetime, timezone
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.auth import Principal, ServicePrincipal, require_permission
from app.core.db import get_session
from app.models.crm import UserFunnelStageHistory
from app.models.identity import User
from app.models.registration import (
    Consultation,
    MentorAssignment,
    RegistrationVerification,
)
from app.schemas.registration import (
    ConsultationCreate,
    ConsultationOut,
    MentorAssign,
    MentorAssignmentOut,
    RegistrationDatesOut,
    RegistrationSummaryOut,
    VerificationCreate,
    VerificationOut,
)
from app.services.access import ensure_user_access, get_user_or_404

router = APIRouter()

REFERRAL_LINK_ONLY_FOR_LINK_SENT_DETAIL = (
    "referral_link is only allowed together with status='link_sent'"
)
TARGET_NOT_PARTNER_DETAIL = "user_id must have the partner role"
MENTOR_NOT_FOUND_DETAIL = "mentor_user_id does not exist"
MENTOR_IS_SELF_DETAIL = "mentor_user_id must differ from the target user"
# Raised by uq_mentor_open_per_user when a concurrent assign leaves an open
# row (the read-then-close race); the loser of the race gets 409.
OPEN_MENTOR_ASSIGNMENT_CONFLICT_DETAIL = "another open mentor assignment exists"

STATUS_LINK_SENT = "link_sent"
STATUS_REGISTRATION_CONFIRMED = "registration_confirmed"
STATUS_ACTIVE_MEMBERSHIP = "active_membership_confirmed"
STATUS_REJECTED = "rejected"


def _actor_id(principal: Principal) -> Optional[int]:
    """NULL for trusted service principals (no personal profile)."""
    if isinstance(principal, ServicePrincipal):
        return None
    return principal.user.id


@router.post(
    "/users/{user_id}/registration/status",
    response_model=VerificationOut,
    status_code=status.HTTP_201_CREATED,
)
async def append_verification_status(
    user_id: int,
    payload: VerificationCreate,
    principal: Principal = Depends(require_permission("registrations:verify")),
    session: AsyncSession = Depends(get_session),
) -> RegistrationVerification:
    if payload.referral_link is not None and payload.status != STATUS_LINK_SENT:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail=REFERRAL_LINK_ONLY_FOR_LINK_SENT_DETAIL,
        )
    await get_user_or_404(session, user_id)
    await ensure_user_access(principal, session, user_id)

    record = RegistrationVerification(
        user_id=user_id,
        status=payload.status,
        referral_link=payload.referral_link,
        note=payload.note,
        changed_by=_actor_id(principal),
    )
    session.add(record)
    try:
        await session.commit()
    except IntegrityError as exc:
        await session.rollback()
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Verification record violates a database constraint",
        ) from exc
    await session.refresh(record)
    return record


@router.get(
    "/users/{user_id}/registration",
    response_model=RegistrationSummaryOut,
)
async def get_registration_summary(
    user_id: int,
    principal: Principal = Depends(require_permission("registrations:read")),
    session: AsyncSession = Depends(get_session),
) -> RegistrationSummaryOut:
    """Current status (= latest record) + tracked dates + loss reasons.

    Without any verification record the status is 'not_started'.
    """
    await get_user_or_404(session, user_id)
    await ensure_user_access(principal, session, user_id)

    latest = (
        await session.execute(
            select(RegistrationVerification)
            .where(RegistrationVerification.user_id == user_id)
            .order_by(
                RegistrationVerification.created_at.desc(),
                RegistrationVerification.id.desc(),
            )
            .limit(1)
        )
    ).scalar_one_or_none()

    dates = RegistrationDatesOut(
        last_check=latest.created_at if latest is not None else None
    )

    dates.first_contact = await session.scalar(
        select(func.min(UserFunnelStageHistory.entered_at)).where(
            UserFunnelStageHistory.user_id == user_id
        )
    )
    # terms_requested scans the CUSTOMER funnel only: `registration_pending`
    # (and any future shared stage codes) already exists in both funnels, so
    # an unfiltered search could pick up partner-funnel rows (MVP-003a).
    dates.terms_requested = await session.scalar(
        select(func.min(UserFunnelStageHistory.entered_at)).where(
            UserFunnelStageHistory.user_id == user_id,
            UserFunnelStageHistory.funnel_type == "customer",
            UserFunnelStageHistory.stage_code == "membership_interested",
        )
    )
    dates.consultation = await session.scalar(
        select(
            func.coalesce(Consultation.consultation_date, Consultation.created_at)
        )
        .where(Consultation.user_id == user_id)
        .order_by(
            func.coalesce(Consultation.consultation_date, Consultation.created_at),
            Consultation.id,
        )
        .limit(1)
    )
    for field, verification_status in (
        ("referral_link_sent", STATUS_LINK_SENT),
        ("registration_confirmed", STATUS_REGISTRATION_CONFIRMED),
        ("activity_confirmed", STATUS_ACTIVE_MEMBERSHIP),
    ):
        setattr(
            dates,
            field,
            await session.scalar(
                select(func.min(RegistrationVerification.created_at)).where(
                    RegistrationVerification.user_id == user_id,
                    RegistrationVerification.status == verification_status,
                )
            ),
        )

    loss_reasons: list[str] = (
        (
            await session.execute(
                select(RegistrationVerification.note)
                .where(
                    RegistrationVerification.user_id == user_id,
                    RegistrationVerification.status == STATUS_REJECTED,
                    RegistrationVerification.note.is_not(None),
                )
                .order_by(
                    RegistrationVerification.created_at,
                    RegistrationVerification.id,
                )
            )
        )
        .scalars()
        .all()
    )

    return RegistrationSummaryOut(
        current_status=latest.status if latest is not None else "not_started",
        status_changed_at=latest.created_at if latest is not None else None,
        dates=dates,
        loss_reasons=list(loss_reasons),
    )


@router.get(
    "/users/{user_id}/registration/history",
    response_model=list[VerificationOut],
)
async def get_verification_history(
    user_id: int,
    principal: Principal = Depends(require_permission("registrations:read")),
    session: AsyncSession = Depends(get_session),
) -> list[RegistrationVerification]:
    await get_user_or_404(session, user_id)
    await ensure_user_access(principal, session, user_id)

    stmt = (
        select(RegistrationVerification)
        .where(RegistrationVerification.user_id == user_id)
        .order_by(RegistrationVerification.created_at, RegistrationVerification.id)
    )
    return list((await session.execute(stmt)).scalars().all())


# --- Consultations (ТЗ §4.7 п.3; append-only) -------------------------------


@router.post(
    "/users/{user_id}/consultations",
    response_model=ConsultationOut,
    status_code=status.HTTP_201_CREATED,
)
async def create_consultation(
    user_id: int,
    payload: ConsultationCreate,
    principal: Principal = Depends(require_permission("funnel:write")),
    session: AsyncSession = Depends(get_session),
) -> Consultation:
    await get_user_or_404(session, user_id)
    await ensure_user_access(principal, session, user_id)

    consultation_kwargs: dict = {
        "user_id": user_id,
        "summary": payload.summary,
        "note": payload.note,
        "created_by": _actor_id(principal),
    }
    if payload.consultation_date is not None:
        # Only set when provided; otherwise the CURRENT_TIMESTAMP server
        # default fills consultation_date with the same timestamp as
        # created_at ("defaults to created_at", ТЗ §4.7 п.3).
        consultation_kwargs["consultation_date"] = payload.consultation_date
    consultation = Consultation(**consultation_kwargs)
    session.add(consultation)
    try:
        await session.commit()
    except IntegrityError as exc:
        await session.rollback()
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Consultation violates a database constraint",
        ) from exc
    await session.refresh(consultation)
    return consultation


@router.get(
    "/users/{user_id}/consultations",
    response_model=list[ConsultationOut],
)
async def list_consultations(
    user_id: int,
    principal: Principal = Depends(require_permission("funnel:read")),
    session: AsyncSession = Depends(get_session),
) -> list[Consultation]:
    await get_user_or_404(session, user_id)
    await ensure_user_access(principal, session, user_id)

    stmt = (
        select(Consultation)
        .where(Consultation.user_id == user_id)
        .order_by(
            func.coalesce(Consultation.consultation_date, Consultation.created_at),
            Consultation.id,
        )
    )
    return list((await session.execute(stmt)).scalars().all())


# --- Mentor assignments (ТЗ §4.7 п.4) ---------------------------------------


@router.post(
    "/users/{user_id}/mentor",
    response_model=MentorAssignmentOut,
    status_code=status.HTTP_201_CREATED,
)
async def assign_mentor(
    user_id: int,
    payload: MentorAssign,
    principal: Principal = Depends(require_permission("teams:manage")),
    session: AsyncSession = Depends(get_session),
) -> MentorAssignment:
    target = await get_user_or_404(session, user_id)
    await ensure_user_access(principal, session, user_id)

    target_roles = {role.code for role in target.roles}
    if "partner" not in target_roles:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail=TARGET_NOT_PARTNER_DETAIL,
        )
    if payload.mentor_user_id == user_id:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail=MENTOR_IS_SELF_DETAIL,
        )
    if await session.get(User, payload.mentor_user_id) is None:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail=MENTOR_NOT_FOUND_DETAIL,
        )

    # Close every open assignment (a fact fix inside the assign logic, not a
    # history edit); the previous mentor row itself is never modified beyond
    # the closure fields.
    open_assignments = (
        (
            await session.execute(
                select(MentorAssignment).where(
                    MentorAssignment.user_id == user_id,
                    MentorAssignment.ended_at.is_(None),
                )
            )
        )
        .scalars()
        .all()
    )
    now = datetime.now(timezone.utc)
    for open_assignment in open_assignments:
        open_assignment.ended_at = now
        open_assignment.end_note = "reassigned"

    assignment = MentorAssignment(
        user_id=user_id,
        mentor_user_id=payload.mentor_user_id,
        assigned_by=_actor_id(principal),
    )
    session.add(assignment)
    try:
        await session.commit()
    except IntegrityError as exc:
        # uq_mentor_open_per_user: a concurrent assign left an open row that
        # this transaction's read did not see (read-then-close race).
        await session.rollback()
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=OPEN_MENTOR_ASSIGNMENT_CONFLICT_DETAIL,
        ) from exc
    await session.refresh(assignment)
    return assignment


@router.get(
    "/users/{user_id}/mentors",
    response_model=list[MentorAssignmentOut],
)
async def list_mentor_assignments(
    user_id: int,
    principal: Principal = Depends(require_permission("teams:read")),
    session: AsyncSession = Depends(get_session),
) -> list[MentorAssignment]:
    await get_user_or_404(session, user_id)
    await ensure_user_access(principal, session, user_id)

    stmt = (
        select(MentorAssignment)
        .where(MentorAssignment.user_id == user_id)
        .order_by(MentorAssignment.assigned_at, MentorAssignment.id)
    )
    return list((await session.execute(stmt)).scalars().all())
