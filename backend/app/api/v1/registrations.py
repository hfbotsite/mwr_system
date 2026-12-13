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

from collections import Counter
from datetime import datetime, timezone
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy import func, or_, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.auth import Principal, ServicePrincipal, require_permission
from app.core.db import get_session
from app.models.identity import User
from app.models.registration import (
    Consultation,
    MentorAssignment,
    RegistrationVerification,
)
from app.schemas.registration import (
    CONSULTATION_OUTCOMES,
    SurveyAnswerOut,
    ConsultationCreate,
    ConsultationOut,
    ConsultationQueueOut,
    ConsultationUpdate,
    MentorAssign,
    MentorAssignmentOut,
    RegistrationSummaryOut,
    VerificationCreate,
    VerificationOut,
)
from app.services.access import (
    ensure_user_access,
    get_user_or_404,
    lead_scope_conditions,
)
from app.models.audience import Intent, UserIntent
from app.models.crm import Lead
from app.models.geo import Country
from app.bot.survey import answers_ru
from app.models.identity import BotSurvey, TelegramAccount
from app.services.names import resolve_user_names
from app.services.registration import build_registration_summary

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
    return await build_registration_summary(session, user_id)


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


# --- Consultations queue (D-052) --------------------------------------------


async def _queue_rows(
    session: AsyncSession, rows: list[Consultation], can_see_email: bool
) -> list[ConsultationQueueOut]:
    user_ids = sorted({row.user_id for row in rows})
    names = await resolve_user_names(session, user_ids, can_see_email)
    accounts = {}
    locales = {}
    countries = {}
    country_names: dict[str, str] = {}
    if user_ids:
        for acc in (
            await session.execute(
                select(TelegramAccount).where(
                    TelegramAccount.user_id.in_(user_ids),
                    TelegramAccount.is_primary.is_(True),
                )
            )
        ).scalars():
            accounts.setdefault(acc.user_id, acc)
        for uid, locale, country in (
            await session.execute(
                select(User.id, User.locale, User.country_code).where(
                    User.id.in_(user_ids)
                )
            )
        ).all():
            locales[uid] = locale
            countries[uid] = country
    if any(countries.values()):
        # D-075: the Russian names of the chosen countries (the queue is
        # read by the staff in Russian; COUNTRY_MANAGEMENT.md reference).
        for code, name in (
            await session.execute(
                select(Country.code, Country.name_ru).where(
                    Country.code.in_({c for c in countries.values() if c})
                )
            )
        ).all():
            country_names[code] = name
    interests: dict[int, list[str]] = {}
    if user_ids:
        for uid, name, code in (
            await session.execute(
                select(UserIntent.user_id, Intent.name_ru, Intent.code)
                .join(Intent, Intent.id == UserIntent.intent_id)
                .where(UserIntent.user_id.in_(user_ids))
                .order_by(UserIntent.id)
            )
        ).all():
            label = name or code
            if label not in interests.setdefault(uid, []):
                interests[uid].append(label)
    surveys: dict[int, list[SurveyAnswerOut]] = {}
    if user_ids:
        for uid, answers in (
            await session.execute(
                select(BotSurvey.user_id, BotSurvey.answers).where(
                    BotSurvey.user_id.in_(user_ids)
                )
            )
        ).all():
            surveys[uid] = [
                SurveyAnswerOut(question=question, answer=answer)
                for question, answer in answers_ru(answers or {})
            ]
    result = []
    for row in rows:
        account = accounts.get(row.user_id)
        result.append(
            ConsultationQueueOut(
                id=row.id,
                user_id=row.user_id,
                user_name=names.get(row.user_id),
                telegram_username=account.username if account else None,
                telegram_user_id=account.telegram_user_id if account else None,
                locale=locales.get(row.user_id),
                country_code=countries.get(row.user_id),
                country_name=country_names.get(countries.get(row.user_id) or ""),
                status=row.status,
                summary=row.summary,
                note=row.note,
                created_at=row.created_at,
                interests=interests.get(row.user_id, []),
                consultation_date=row.consultation_date,
                survey=surveys.get(row.user_id, []),
                outcome=row.outcome,
            )
        )
    return result


def _can_see_email(principal: Principal) -> bool:
    from app.core.auth import user_permissions

    return not isinstance(principal, ServicePrincipal) and (
        "users:read" in user_permissions(principal)
    )


@router.get("/consultations")
async def list_consultation_queue(
    consultation_status: Optional[str] = Query(None, alias="status"),
    limit: int = Query(50, ge=1, le=200),
    offset: int = Query(0, ge=0),
    principal: Principal = Depends(require_permission("leads:read")),
    session: AsyncSession = Depends(get_session),
) -> dict:
    """Consultations queue (D-052). A request is visible with the same
    scope as the person's lead (team managers and partners see their own
    people); ``status`` filters new / handled rows."""
    conditions = await lead_scope_conditions(principal, session)
    filters = []
    if conditions is not None:
        scoped_users = select(Lead.user_id).where(or_(*conditions))
        filters.append(Consultation.user_id.in_(scoped_users))
    if consultation_status:
        filters.append(Consultation.status == consultation_status)
    can_see_email = _can_see_email(principal)
    if consultation_status == "new":
        # D-053: one row per person — several open requests (made before the
        # rule) collapse into the earliest one and are counted on it.
        every = (
            await session.execute(
                select(Consultation)
                .where(*filters)
                .order_by(Consultation.created_at, Consultation.id)
            )
        ).scalars().all()
        earliest: dict[int, Consultation] = {}
        for row in every:
            earliest.setdefault(row.user_id, row)
        rows = list(earliest.values())
        total = len(rows)
        page = rows[offset : offset + limit]
        items = await _queue_rows(session, page, can_see_email)
        open_count = Counter(row.user_id for row in every)
        for item in items:
            item.open_requests = open_count[item.user_id]
        return {"total": total, "items": items}
    total = await session.scalar(
        select(func.count()).select_from(Consultation).where(*filters)
    )
    rows = (
        await session.execute(
            select(Consultation)
            .where(*filters)
            .order_by(Consultation.created_at.desc(), Consultation.id.desc())
            .limit(limit)
            .offset(offset)
        )
    ).scalars().all()
    return {"total": total or 0, "items": await _queue_rows(session, list(rows), can_see_email)}


@router.patch("/consultations/{consultation_id}", response_model=ConsultationQueueOut)
async def update_consultation(
    consultation_id: int,
    payload: ConsultationUpdate,
    principal: Principal = Depends(require_permission("funnel:write")),
    session: AsyncSession = Depends(get_session),
) -> ConsultationQueueOut:
    """Mark a consultation request handled (or new again), add a note
    (D-052). The caller must also have access to the person.
    D-067: «handled» needs the result of the consultation — chosen in this
    request or stored earlier; «new» again clears it (it is chosen anew)."""
    if payload.status not in ("new", "handled"):
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_ENTITY,
            "Статус консультации может быть только «new» или «handled»",
        )
    row = await session.get(Consultation, consultation_id)
    if row is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Consultation not found")
    await ensure_user_access(principal, session, row.user_id)
    if payload.outcome is not None and payload.outcome not in CONSULTATION_OUTCOMES:
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_ENTITY,
            "Неизвестный результат консультации",
        )
    if payload.status == "handled" and payload.outcome is None and row.outcome is None:
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_ENTITY,
            "Выберите результат консультации",
        )
    row.status = payload.status
    if payload.note is not None:
        row.note = payload.note
    if payload.outcome is not None:
        row.outcome = payload.outcome
    elif payload.status == "new":
        row.outcome = None
    if payload.status == "handled":
        # D-053: «handled» closes the person's request as a whole — every
        # other open request of the same person is handled with it.
        siblings = (
            await session.execute(
                select(Consultation).where(
                    Consultation.user_id == row.user_id,
                    Consultation.status == "new",
                    Consultation.id != row.id,
                )
            )
        ).scalars().all()
        for sibling in siblings:
            sibling.status = "handled"
            # The person's request is closed as a whole (D-053): the result
            # of the consultation applies to every closed request of them.
            sibling.outcome = sibling.outcome or row.outcome
    await session.commit()
    await session.refresh(row)
    return (await _queue_rows(session, [row], _can_see_email(principal)))[0]


@router.delete("/consultations/{consultation_id}")
async def delete_consultation(
    consultation_id: int,
    principal: Principal = Depends(require_permission("funnel:write")),
    session: AsyncSession = Depends(get_session),
) -> dict:
    """Erase a consultation record (D-056, owner request: get rid of stale
    rows). Same permission and access scope as marking it handled."""
    row = await session.get(Consultation, consultation_id)
    if row is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Consultation not found")
    await ensure_user_access(principal, session, row.user_id)
    await session.delete(row)
    await session.commit()
    return {"deleted": consultation_id}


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
