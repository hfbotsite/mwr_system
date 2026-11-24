"""Consent services (MVP-006): append-only consent records + current state.

Business rules: PRIVACY_AND_CONSENT.md (ТЗ §4.15, acceptance scenario
ТЗ §7.2-16 — revocation). Invariants:

* append-only: recording a consent INSERTs a new row; nothing is updated
  or deleted — the grant/revocation history is compliance evidence;
* a revocation (``granted=False``) is accepted ALWAYS, including when no
  prior grant row exists (the user may withdraw at any time; the refusal
  itself is a fact);
* the current state is the latest row per consent type by (created_at, id)
  — never a denormalized flag;
* ``consent_type`` must exist in the reference (422-analogue otherwise).

``source`` records the channel: 'mini_app' (self-service API — the Mini
App user), 'bot' (trusted service principal acting for a Telegram user),
'web_admin' (reserved for the future staff UI).
"""

from dataclasses import dataclass
from datetime import datetime
from typing import Optional

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.security import CONSENT_SOURCES, Consent, ConsentType


class UnknownConsentTypeError(Exception):
    """The given consent type code is not in the reference."""


class InvalidConsentSourceError(Exception):
    """A source value outside the allowed vocabulary."""


async def list_consent_types(session: AsyncSession) -> list[ConsentType]:
    """The reference (both MVP types), stable order by code."""
    rows = await session.execute(select(ConsentType).order_by(ConsentType.code))
    return list(rows.scalars().all())


async def record_consent(
    session: AsyncSession,
    user_id: int,
    consent_type_code: str,
    granted: bool,
    source: str,
) -> Consent:
    """Append one consent fact and return it (committed).

    Raises UnknownConsentTypeError for a code outside the reference and
    InvalidConsentSourceError for a source outside the vocabulary — the
    API layer maps both to 422.
    """
    if source not in CONSENT_SOURCES:
        raise InvalidConsentSourceError(f"unknown consent source: {source!r}")
    consent_type = (
        await session.execute(
            select(ConsentType).where(ConsentType.code == consent_type_code)
        )
    ).scalar_one_or_none()
    if consent_type is None:
        raise UnknownConsentTypeError(
            f"unknown consent type: {consent_type_code!r}"
        )
    row = Consent(
        user_id=user_id,
        consent_type_code=consent_type.code,
        granted=granted,
        source=source,
    )
    session.add(row)
    await session.commit()
    await session.refresh(row)
    return row


@dataclass(frozen=True)
class ConsentCurrent:
    """Current consent state of one type."""

    consent_type_code: str
    granted: bool
    changed_at: Optional[datetime]


async def current_consents(
    session: AsyncSession, user_id: int
) -> dict[str, ConsentCurrent]:
    """Latest consent state per reference type for the user.

    Types without any record come back as ``granted=False`` with
    ``changed_at=None`` (a missing record is NOT a grant). ``source`` is
    intentionally not exposed here — the current-state view answers
    "what is in force now"; the full audit trail stays in the history.
    """
    types = await list_consent_types(session)
    rows = (
        await session.execute(
            select(Consent)
            .where(Consent.user_id == user_id)
            .order_by(Consent.created_at, Consent.id)
        )
    ).scalars()
    latest: dict[str, Consent] = {}
    for row in rows:
        # Ascending order: the last row seen per type wins (created_at, id).
        latest[row.consent_type_code] = row
    return {
        consent_type.code: ConsentCurrent(
            consent_type_code=consent_type.code,
            granted=latest[consent_type.code].granted
            if consent_type.code in latest
            else False,
            changed_at=latest[consent_type.code].created_at
            if consent_type.code in latest
            else None,
        )
        for consent_type in types
    }


async def consent_history(
    session: AsyncSession, user_id: int
) -> list[Consent]:
    """Full append-only audit trail (staff view), oldest first."""
    rows = await session.execute(
        select(Consent)
        .where(Consent.user_id == user_id)
        .order_by(Consent.created_at, Consent.id)
    )
    return list(rows.scalars().all())
