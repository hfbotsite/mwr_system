"""Registration summary service (extracted from the MVP-003 endpoint).

Shared by the Web Admin API (registrations.py) and the router bot
(``get_registration_summary`` — MVP-004). The caller is responsible for
authentication/scoping; this function only computes the summary for a
user whose records exist in the DB (unknown users yield the default
'not_started' summary).
"""

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.crm import UserFunnelStageHistory
from app.models.registration import Consultation, RegistrationVerification
from app.schemas.registration import RegistrationDatesOut, RegistrationSummaryOut

STATUS_LINK_SENT = "link_sent"
STATUS_REGISTRATION_CONFIRMED = "registration_confirmed"
STATUS_ACTIVE_MEMBERSHIP = "active_membership_confirmed"
STATUS_REJECTED = "rejected"


async def build_registration_summary(
    session: AsyncSession, user_id: int
) -> RegistrationSummaryOut:
    """Current status (= latest record) + tracked dates + loss reasons.

    Without any verification record the status is 'not_started'.
    """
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
        select(func.coalesce(Consultation.consultation_date, Consultation.created_at))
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
