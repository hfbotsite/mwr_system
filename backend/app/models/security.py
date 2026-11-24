"""Consent records (MVP-006): privacy consents with append-only history.

Business rules: PRIVACY_AND_CONSENT.md (ТЗ §4.15, acceptance scenario
ТЗ §7.2-16 — consent revocation). Every change of mind is a NEW row; the
current state is the latest row per consent type by (created_at, id).
Nothing is ever updated or deleted through the API — the history of
grants/revocations is itself the compliance evidence.

* ``consent_types`` — the reference vocabulary (code + EN/RU names),
  seeded insert-if-missing (migration 0010 / app.models.seed).
* ``consents`` — one append-only fact per (user, type, granted, source).

No DB CHECK constraints: values are validated at the schema/service level
with Literal sets (same QA practice as ``leads.type``, MVP-002).
"""

from datetime import datetime
from typing import Optional

from sqlalchemy import (
    Boolean,
    DateTime,
    ForeignKey,
    Index,
    String,
    func,
)
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import Base
from app.models.identity import BIGINT_PK

# Channel through which the consent was expressed (``consents.source``).
CONSENT_SOURCES = ("mini_app", "bot", "web_admin")

# The two MVP consent types (PRIVACY_AND_CONSENT.md §2); codes are the
# stable vocabulary — renames would be a DECISION_LOG matter.
CONSENT_TYPE_CODES = ("marketing_messages", "data_processing")


class ConsentType(Base):
    """Reference of consent types (PRIVACY_AND_CONSENT.md)."""

    __tablename__ = "consent_types"

    id: Mapped[int] = mapped_column(BIGINT_PK, primary_key=True)
    code: Mapped[str] = mapped_column(String(32), unique=True, nullable=False)
    name_en: Mapped[Optional[str]] = mapped_column(String(120), nullable=True)
    name_ru: Mapped[Optional[str]] = mapped_column(String(120), nullable=True)


class Consent(Base):
    """One append-only consent fact (grant OR revocation).

    Current state = latest row per (user_id, consent_type_code) ordered by
    (created_at, id). A revocation (granted=False) is always accepted —
    even without a prior grant row (acceptance scenario ТЗ §7.2-16: the
    user can withdraw a consent at any time, and the refusal itself is a
    fact worth storing).
    """

    __tablename__ = "consents"
    __table_args__ = (
        Index("ix_consents_user_type", "user_id", "consent_type_code"),
    )

    id: Mapped[int] = mapped_column(BIGINT_PK, primary_key=True)
    user_id: Mapped[int] = mapped_column(
        ForeignKey("users.id", ondelete="RESTRICT"), nullable=False
    )
    consent_type_code: Mapped[str] = mapped_column(
        ForeignKey("consent_types.code", ondelete="RESTRICT"), nullable=False
    )
    granted: Mapped[bool] = mapped_column(Boolean, nullable=False)
    source: Mapped[str] = mapped_column(String(16), nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )
