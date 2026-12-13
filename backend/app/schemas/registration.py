"""Pydantic v2 schemas for the registration verification module (MVP-003):
verification records, registration summary, consultations, mentors."""

from datetime import datetime, timezone
from typing import Literal, Optional

from pydantic import BaseModel, ConfigDict, Field, field_validator

VerificationStatus = Literal[
    "not_started",
    "link_sent",
    "awaiting_confirmation",
    "registration_confirmed",
    "active_membership_confirmed",
    "rejected",
    "needs_review",
]


# --- Verification records ---------------------------------------------------


class VerificationCreate(BaseModel):
    status: VerificationStatus
    note: Optional[str] = Field(default=None, max_length=2000)
    # Accepted ONLY together with status='link_sent' (422 otherwise;
    # REGISTRATION_VERIFICATION.md).
    referral_link: Optional[str] = Field(default=None, max_length=500)


class VerificationOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    user_id: int
    status: str
    referral_link: Optional[str] = None
    note: Optional[str] = None
    changed_by: Optional[int] = None
    created_at: datetime


class RegistrationDatesOut(BaseModel):
    """Tracked dates (BUSINESS_REQUIREMENTS §2 / ТЗ §4.6); each nullable."""

    first_contact: Optional[datetime] = None
    terms_requested: Optional[datetime] = None
    consultation: Optional[datetime] = None
    referral_link_sent: Optional[datetime] = None
    registration_confirmed: Optional[datetime] = None
    activity_confirmed: Optional[datetime] = None
    last_check: Optional[datetime] = None


class RegistrationSummaryOut(BaseModel):
    current_status: str
    status_changed_at: Optional[datetime] = None
    dates: RegistrationDatesOut
    loss_reasons: list[str] = []


# --- Consultations ----------------------------------------------------------


class ConsultationCreate(BaseModel):
    # Defaults to created_at when omitted (ТЗ §4.7 п.3).
    consultation_date: Optional[datetime] = None
    summary: Optional[str] = Field(default=None, max_length=500)
    note: Optional[str] = Field(default=None, max_length=2000)

    @field_validator("consultation_date")
    @classmethod
    def naive_datetime_means_utc(cls, value: Optional[datetime]) -> Optional[datetime]:
        """Naive datetimes are interpreted as UTC (MVP-003a).

        A client without timezone info means UTC, not the server's local
        zone; tz-aware values are kept as-is (PostgreSQL normalizes to UTC
        on storage). Keeps backdated consultations comparable with
        created_at / other tracked dates across deployments.
        """
        if value is None:
            return None
        if value.tzinfo is None:
            return value.replace(tzinfo=timezone.utc)
        return value


class ConsultationOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    user_id: int
    consultation_date: Optional[datetime] = None
    summary: Optional[str] = None
    note: Optional[str] = None
    status: str = "new"
    created_by: Optional[int] = None
    created_at: datetime


# --- Mentors ----------------------------------------------------------------


class MentorAssign(BaseModel):
    mentor_user_id: int


class MentorAssignmentOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    user_id: int
    mentor_user_id: int
    assigned_by: Optional[int] = None
    assigned_at: datetime
    ended_at: Optional[datetime] = None
    end_note: Optional[str] = None


# D-067 (owner, 09.12.2026): what a consultation ended with. A consultation
# is not marked «handled» until the employee chooses one of these.
CONSULTATION_OUTCOMES: dict[str, str] = {
    "presentation": "Презентация",
    "come_back_later": "Вернуться позже",
    "in_progress": "В работе",
    "payment": "Оплата",
    "team_member": "Член команды",
}


class ConsultationUpdate(BaseModel):
    """D-052: mark a consultation request handled (or new again), add a
    note. D-067: ``outcome`` — the result of the consultation; it must be
    present (here or already stored) when ``status`` is «handled»."""

    status: str
    note: Optional[str] = None
    outcome: Optional[str] = None


class SurveyAnswerOut(BaseModel):
    """One answer of the bot survey (D-066) for the staff: the Russian name
    of the question and of the chosen options."""

    question: str
    answer: str


class ConsultationQueueOut(BaseModel):
    """One row of the consultations queue (D-052; D-066 adds the booked Zoom
    consultation and the survey answers)."""

    id: int
    user_id: int
    user_name: Optional[str] = None
    telegram_username: Optional[str] = None
    telegram_user_id: Optional[int] = None
    locale: Optional[str] = None
    country_code: Optional[str] = None
    # D-075: the country in Russian for the queue (the staff reads RU);
    # None while the person has not chosen a country in the bot.
    country_name: Optional[str] = None
    status: str
    summary: Optional[str] = None
    note: Optional[str] = None
    created_at: datetime
    interests: list[str] = []
    # D-053: open requests the person made in total (the queue shows one row).
    open_requests: int = 1
    # D-067: the result of the consultation (a code of CONSULTATION_OUTCOMES).
    outcome: Optional[str] = None
    # D-066: the booked Zoom consultation in the CLIENT's time (None — the
    # person asked for a consultation without choosing a moment) and the
    # answers the person gave to the bot survey.
    consultation_date: Optional[datetime] = None
    survey: list[SurveyAnswerOut] = []
