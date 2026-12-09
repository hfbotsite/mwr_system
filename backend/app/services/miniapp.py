"""Telegram Mini App services (MVP-006): initData verification + auth.

SECURITY invariant (AGENTS.md): initData is verified SERVER-side against
the bot token's signature; client-sent data is never trusted. The
Telegram Mini Apps algorithm:

    data_check_string = "\n".join(sorted "key=value" pairs, hash excluded)
    secret_key        = HMAC_SHA256(key=b"WebAppData", message=bot_token)
    hash              = HMAC_SHA256(secret_key, data_check_string) as hex

The comparison is constant-time (``secrets.compare_digest``). On top of
the signature, ``auth_date`` must be within
``settings.miniapp_initdata_ttl_seconds`` (replay protection: an
intercepted initData stops working after the TTL even if the signature is
still valid) and must not be in the future beyond a small clock-skew
allowance.

The user identity is extracted ONLY from the signature-verified ``user``
field. Find-or-create mirrors the bot logic (one person — one primary
record: a repeated auth returns the SAME user, never a duplicate) and the
session reuses the existing human-principal mechanism
(``sessions`` table, SHA-256-hashed bearer token).

An empty ``settings.bot_token`` disables Mini App auth entirely (503
analogue) — the check happens BEFORE any signature work (fail closed).
"""

import hashlib
import hmac
import json
import logging
import re
import secrets
import urllib.parse
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Optional

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.bot.services import (
    ensure_pool_lead,
    locale_from_telegram,
    open_consultation,
)
from app.bot.texts import text
from app.core.config import Settings
from app.core.security import generate_session_token, hash_token
from app.models.identity import Session, TelegramAccount, User
from app.models.operations import Notification
from app.models.registration import Consultation

logger = logging.getLogger(__name__)

AUTH_DISABLED_DETAIL = "mini app auth is disabled"
INVALID_INIT_DATA_DETAIL = "Invalid Telegram initData"

_INIT_DATA_HASH_KEY = "hash"
_INIT_DATA_AUTH_DATE_KEY = "auth_date"
_INIT_DATA_USER_KEY = "user"

# initData hash is always a 64-char lowercase/uppercase hex digest.
_INIT_DATA_HASH_RE = re.compile(r"[0-9a-fA-F]{64}")

# auth_date slightly in the future is accepted (client/server clock skew);
# anything further ahead is a forged/replayed payload (review MVP-006a).
AUTH_DATE_MAX_CLOCK_SKEW_SECONDS = 60


class MiniAppAuthDisabled(Exception):
    """bot_token is not configured — Mini App auth is off (503-analogue)."""


class MiniAppAuthError(Exception):
    """Invalid signature, malformed structure or stale auth_date (401)."""


@dataclass(frozen=True)
class MiniAppIdentity:
    """Telegram identity parsed from signature-verified initData.

    ``auth_date`` (unix seconds) rides along for the freshness check.
    """

    telegram_user_id: int
    username: Optional[str]
    first_name: Optional[str]
    last_name: Optional[str]
    language_code: Optional[str]
    auth_date: int


def verify_init_data(init_data: str, bot_token: str) -> MiniAppIdentity:
    """Verify the initData signature and extract the Telegram identity.

    Raises MiniAppAuthDisabled when ``bot_token`` is empty (checked before
    any parsing/signature work) and MiniAppAuthError for a malformed
    structure, a bad signature or a stale ``auth_date`` (TTL is checked
    by the caller via :func:`ensure_init_data_freshness` — this function
    only validates the cryptographic part).
    """
    if not bot_token:
        raise MiniAppAuthDisabled(AUTH_DISABLED_DETAIL)
    try:
        pairs = urllib.parse.parse_qsl(init_data, keep_blank_values=True)
    except ValueError as exc:
        raise MiniAppAuthError(INVALID_INIT_DATA_DETAIL) from exc
    fields = dict(pairs)
    provided_hash = fields.pop(_INIT_DATA_HASH_KEY, None)
    if not provided_hash or not pairs:
        raise MiniAppAuthError(INVALID_INIT_DATA_DETAIL)
    # The hash must be exactly 64 hex digits. Without this guard a non-ASCII
    # value would blow up inside compare_digest (TypeError → 500) instead of
    # the uniform 401 (review MVP-006a).
    if not _INIT_DATA_HASH_RE.fullmatch(provided_hash):
        raise MiniAppAuthError(INVALID_INIT_DATA_DETAIL)

    data_check_string = "\n".join(
        f"{key}={value}" for key, value in sorted(fields.items())
    )
    secret_key = hmac.new(
        b"WebAppData", bot_token.encode("utf-8"), hashlib.sha256
    ).digest()
    computed_hash = hmac.new(
        secret_key, data_check_string.encode("utf-8"), hashlib.sha256
    ).hexdigest()
    # compare_digest in BYTES: the str variant rejects non-ASCII input with
    # TypeError instead of returning False (hex format is enforced above).
    if not secrets.compare_digest(
        computed_hash.encode(), provided_hash.lower().encode()
    ):
        raise MiniAppAuthError(INVALID_INIT_DATA_DETAIL)

    return _extract_identity(fields)


def _extract_identity(fields: dict[str, str]) -> MiniAppIdentity:
    """Parse auth_date + the verified ``user`` JSON payload (401 on junk)."""
    raw_auth_date = fields.get(_INIT_DATA_AUTH_DATE_KEY)
    try:
        auth_date = int(raw_auth_date) if raw_auth_date is not None else None
    except ValueError as exc:
        raise MiniAppAuthError(INVALID_INIT_DATA_DETAIL) from exc
    if auth_date is None:
        raise MiniAppAuthError(INVALID_INIT_DATA_DETAIL)

    raw_user = fields.get(_INIT_DATA_USER_KEY)
    if not raw_user:
        raise MiniAppAuthError(INVALID_INIT_DATA_DETAIL)
    try:
        user_payload = json.loads(raw_user)
    except ValueError as exc:
        raise MiniAppAuthError(INVALID_INIT_DATA_DETAIL) from exc
    if not isinstance(user_payload, dict):
        raise MiniAppAuthError(INVALID_INIT_DATA_DETAIL)
    telegram_user_id = user_payload.get("id")
    if not isinstance(telegram_user_id, int):
        raise MiniAppAuthError(INVALID_INIT_DATA_DETAIL)

    def _optional_str(key: str) -> Optional[str]:
        value = user_payload.get(key)
        return value if isinstance(value, str) else None

    return MiniAppIdentity(
        telegram_user_id=telegram_user_id,
        username=_optional_str("username"),
        first_name=_optional_str("first_name"),
        last_name=_optional_str("last_name"),
        language_code=_optional_str("language_code"),
        auth_date=auth_date,
    )


def ensure_init_data_freshness(
    auth_date: int, settings: Settings
) -> None:
    """Reject initData signed outside the freshness window (401).

    Both directions are checked: signed longer ago than the configured TTL
    (replay protection) and signed in the future (beyond a small clock-skew
    allowance — an ``auth_date`` hours ahead is a forged payload).
    """
    now = int(datetime.now(timezone.utc).timestamp())
    if (
        auth_date > now + AUTH_DATE_MAX_CLOCK_SKEW_SECONDS
        or now - auth_date > settings.miniapp_initdata_ttl_seconds
    ):
        raise MiniAppAuthError(INVALID_INIT_DATA_DETAIL)


async def _find_or_create_user_once(
    session: AsyncSession,
    *,
    telegram_user_id: int,
    username: Optional[str],
    first_name: Optional[str],
    last_name: Optional[str],
    language_code: Optional[str],
) -> tuple[User, bool]:
    """Find the user behind ``telegram_user_id`` or create it (bot logic).

    Mirrors ``app.bot.services._handle_start_once`` (user + primary
    telegram account, locale from the Telegram language) WITHOUT the
    share-link/touch/lead parts: opening the Mini App from the bot menu
    is not an attribution touch (the /start link already recorded it).
    """
    account = (
        await session.execute(
            select(TelegramAccount).where(
                TelegramAccount.telegram_user_id == telegram_user_id
            )
        )
    ).scalar_one_or_none()
    if account is not None:
        user = await session.get(User, account.user_id)
        if user is None:  # pragma: no cover — FK guarantees the user
            raise MiniAppAuthError(INVALID_INIT_DATA_DETAIL)
        return user, False

    user = User(
        email=None,
        display_name=first_name or username,
        locale=locale_from_telegram(language_code),
        status="active",
    )
    session.add(user)
    await session.flush()  # user.id for the telegram account row
    session.add(
        TelegramAccount(
            user_id=user.id,
            telegram_user_id=telegram_user_id,
            username=username,
            first_name=first_name,
            last_name=last_name,
            language_code=language_code,
            is_primary=True,
        )
    )
    return user, True


async def find_or_create_telegram_user(
    session: AsyncSession,
    identity: MiniAppIdentity,
) -> tuple[User, bool]:
    """Race-safe find-or-create (same contract as bot ``handle_start``)."""
    kwargs = dict(
        telegram_user_id=identity.telegram_user_id,
        username=identity.username,
        first_name=identity.first_name,
        last_name=identity.last_name,
        language_code=identity.language_code,
    )
    try:
        return await _find_or_create_user_once(session, **kwargs)
    except IntegrityError:
        # Lost a parallel find-or-create race (unique telegram_user_id):
        # roll back and resolve the winner's rows.
        await session.rollback()
        return await _find_or_create_user_once(session, **kwargs)


@dataclass(frozen=True)
class MiniAppAuthResult:
    """What the auth endpoint returns to the Mini App."""

    user: User
    session_row: Session
    access_token: str
    expires_at: datetime
    is_new: bool


async def authenticate(
    session: AsyncSession, init_data: str, settings: Settings
) -> MiniAppAuthResult:
    """Full auth flow: verify → freshness → find-or-create → session.

    Committed: the user (when new), the telegram account (when new) and
    the session row. Raises MiniAppAuthDisabled / MiniAppAuthError.
    """
    identity = verify_init_data(init_data, settings.bot_token)
    ensure_init_data_freshness(identity.auth_date, settings)
    user, is_new = await find_or_create_telegram_user(session, identity)

    # A blocked / archived account gets no Mini App session (D-030) — the
    # same refusal as the Web Admin login. Without this check the token was
    # issued and every /me/* request failed with 401. The detail stays
    # uniform so the response reveals nothing about the account state.
    if user.status != "active":
        raise MiniAppAuthError(INVALID_INIT_DATA_DETAIL)

    raw_token = generate_session_token()
    expires_at = datetime.now(timezone.utc) + timedelta(
        days=settings.session_ttl_days
    )
    session_row = Session(
        user_id=user.id,
        token_hash=hash_token(raw_token),
        expires_at=expires_at,
        user_agent="telegram-mini-app",
    )
    session.add(session_row)
    await session.commit()
    return MiniAppAuthResult(
        user=user,
        session_row=session_row,
        access_token=raw_token,
        expires_at=expires_at,
        is_new=is_new,
    )


CONSULTATION_VIA_MINI_APP_SUMMARY = "requested via mini app"


async def request_consultation(
    session: AsyncSession,
    user: User,
    summary: Optional[str],
) -> tuple[Consultation, Notification]:
    """Record the consultation fact (append-only) + acknowledgement.

    Same contract as the bot scenario: a ``consultations`` row plus a
    pending ``notifications`` row delivered by the bot's outbox poller.
    ``created_by`` stays NULL for the Mini App user's own request — the
    column documents the acting STAFF member, and a self-service request
    has none (same as service principals).
    """
    # D-053: one open request per person — a repeated request while the
    # previous one is still «new» adds no row; the acknowledgement goes out.
    await session.execute(
        select(User.id).where(User.id == user.id).with_for_update()
    )
    consultation = await open_consultation(session, user.id)
    created_now = consultation is None
    if consultation is None:
        consultation = Consultation(
            user_id=user.id,
            summary=summary or CONSULTATION_VIA_MINI_APP_SUMMARY,
            created_by=None,
        )
        session.add(consultation)
        await session.flush()
    await ensure_pool_lead(session, user.id)  # D-052
    notification = Notification(
        user_id=user.id,
        text=text(
            user.locale,
            "consultation_requested" if created_now else "consultation_already_open",
        ),
    )
    session.add(notification)
    await session.commit()
    return consultation, notification
