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
