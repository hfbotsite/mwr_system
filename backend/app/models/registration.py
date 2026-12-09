"""Registration verification module (MVP-003).

Business rules: REGISTRATION_VERIFICATION.md (ТЗ §4.9), tracked dates
BUSINESS_REQUIREMENTS §2 / ТЗ §4.6, consultations and mentor assignments
(ТЗ §4.7). Tables correspond to the "Registration" group in DATABASE_DESIGN
§2 (Verification Records — append-only, who/when/ground).

Append-only invariant (AGENTS.md): ``RegistrationVerification`` rows are
never updated or deleted through the API — a wrong status is corrected by
appending a new record. The current status is NOT stored denormalized: it
is always the latest record by (created_at, id).

Consultations record the FACT of a consultation (ТЗ §4.7 п.3) and are also
append-only. ``MentorAssignment`` history records facts: assigning a new
mentor appends a row and closes the previous open one (ended_at) through
the assign endpoint only — the history itself is never edited.

No DB CHECK constraints on status: validated at the schema/endpoint level
with Literal types (same QA practice as ``leads.type``, MVP-002).
"""

from datetime import datetime
from typing import Optional

from sqlalchemy import (
    DateTime,
    ForeignKey,
    Index,
    String,
    Text,
    func,
    text,
)
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import Base
from app.models.identity import BIGINT_PK

VERIFICATION_STATUSES = (
    "not_started",
    "link_sent",
    "awaiting_confirmation",
    "registration_confirmed",
    "active_membership_confirmed",
    "rejected",
    "needs_review",
)


class RegistrationVerification(Base):
    """One append-only verification record (ТЗ §4.9).

    ``referral_link`` is filled ONLY when ``status == 'link_sent'``
    (enforced at the API level with 422). ``changed_by`` is the acting
    manager, NULL for trusted service principals (no personal profile).
    """

    __tablename__ = "registration_verifications"
    __table_args__ = (Index("ix_reg_verif_user", "user_id"),)

    id: Mapped[int] = mapped_column(BIGINT_PK, primary_key=True)
    user_id: Mapped[int] = mapped_column(
        ForeignKey("users.id", ondelete="RESTRICT"), nullable=False
    )
    status: Mapped[str] = mapped_column(String(32), nullable=False)
    referral_link: Mapped[Optional[str]] = mapped_column(
        String(500), nullable=True
    )
    note: Mapped[Optional[str]] = mapped_column(
        Text, nullable=True
    )  # comment / ground (ТЗ §4.9 п.6)
    changed_by: Mapped[Optional[int]] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )


class Consultation(Base):
    """Recorded fact of a consultation (ТЗ §4.7 п.3).

    Append-only: no UPDATE/DELETE endpoints. ``consultation_date`` may be
    omitted — the CURRENT_TIMESTAMP server default fills it with the same
    statement timestamp as ``created_at`` (the documented "defaults to
    created_at" behavior); ``created_by`` is NULL for service principals.
    """

    __tablename__ = "consultations"
    __table_args__ = (Index("ix_consultations_user", "user_id"),)

    id: Mapped[int] = mapped_column(BIGINT_PK, primary_key=True)
    user_id: Mapped[int] = mapped_column(
        ForeignKey("users.id", ondelete="RESTRICT"), nullable=False
    )
    consultation_date: Mapped[Optional[datetime]] = mapped_column(
        DateTime(timezone=True), nullable=True, server_default=func.now()
    )
    summary: Mapped[Optional[str]] = mapped_column(String(500), nullable=True)
    note: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    # D-067: how the consultation ended — the employee's choice from the
    # fixed list (CONSULTATION_OUTCOMES in the schema); a consultation is
    # not marked «handled» without it. None while the request is «new».
    outcome: Mapped[Optional[str]] = mapped_column(String(32), nullable=True)
    # D-052: «Новая» until a responsible employee marks it handled.
    status: Mapped[str] = mapped_column(
        String(16), nullable=False, default="new", server_default="new"
    )
    created_by: Mapped[Optional[int]] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )


class MentorAssignment(Base):
    """Mentor assignment history (ТЗ §4.7 п.4).

    A new assignment appends a row and closes the previous open row
    (``ended_at`` + ``end_note='reassigned'``) — fixing a fact, not editing
    history; the close happens only inside the assign endpoint logic.

    ``uq_mentor_open_per_user`` (MVP-003a, review P2): at most one OPEN
    (``ended_at IS NULL``) assignment per user at the DB level — the assign
    endpoint's read-then-insert is otherwise racy under concurrent assigns.
    """

    __tablename__ = "mentor_assignments"
    __table_args__ = (
        Index("ix_mentor_assignments_user", "user_id"),
        Index("ix_mentor_assignments_mentor", "mentor_user_id"),
        Index(
            "uq_mentor_open_per_user",
            "user_id",
            unique=True,
            postgresql_where=text("ended_at IS NULL"),
            sqlite_where=text("ended_at IS NULL"),
        ),
    )

    id: Mapped[int] = mapped_column(BIGINT_PK, primary_key=True)
    user_id: Mapped[int] = mapped_column(
        ForeignKey("users.id", ondelete="RESTRICT"), nullable=False
    )  # the partner being mentored
    mentor_user_id: Mapped[int] = mapped_column(
        ForeignKey("users.id", ondelete="RESTRICT"), nullable=False
    )
    assigned_by: Mapped[Optional[int]] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    assigned_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )
    ended_at: Mapped[Optional[datetime]] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    end_note: Mapped[Optional[str]] = mapped_column(String(255), nullable=True)
