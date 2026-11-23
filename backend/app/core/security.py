"""Authentication primitives: passwords and internal service key.

Principals (ACCESS_CONTROL.md, MVP-001b):

* People (Web Admin; Mini App later) authenticate with email + password and
  receive a bearer-token session (see app.core.auth).
* Services (bot, background workers) keep using the shared ``X-Internal-Key``
  as a trusted service principal with full access — a deliberate, documented
  decision (DECISION_LOG tech item 4).
* Telegram initData verification will be added with the Mini App (MVP-006).
"""

import hashlib
import secrets

from fastapi import Depends, HTTPException, Request, status

from app.core.config import Settings, get_settings

INTERNAL_KEY_HEADER = "X-Internal-Key"

# OWASP 2024 recommendation for PBKDF2-SHA256 is >= 600k iterations.
PBKDF2_ITERATIONS = 600_000


def hash_password(password: str) -> str:
    """Hash a password with PBKDF2-SHA256 (stdlib; no extra dependency).

    Used for users that can log in (owner now, Web Admin staff later);
    bot users have no password at all.
    """
    salt = secrets.token_hex(16)
    digest = hashlib.pbkdf2_hmac(
        "sha256", password.encode("utf-8"), bytes.fromhex(salt), PBKDF2_ITERATIONS
    )
    return f"pbkdf2_sha256${PBKDF2_ITERATIONS}${salt}${digest.hex()}"


def verify_password(password: str, password_hash: str) -> bool:
    """Verify a password against a stored PBKDF2 hash.

    The iteration count is read from the stored string so it can be raised
    later without invalidating existing hashes (re-hashing on login is a
    future concern, out of MVP-001b scope).
    """
    parts = password_hash.split("$")
    if len(parts) != 4 or parts[0] != "pbkdf2_sha256":
        return False
    try:
        iterations = int(parts[1])
        salt = bytes.fromhex(parts[2])
        expected = bytes.fromhex(parts[3])
    except ValueError:
        return False
    digest = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt, iterations)
    return secrets.compare_digest(digest, expected)


def hash_token(token: str) -> str:
    """SHA-256 hex digest of a bearer token — the only stored form."""
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def generate_session_token() -> str:
    """Generate a fresh raw session token (returned to the client once)."""
    return secrets.token_urlsafe(32)


def verify_internal_key(
    request: Request,
    settings: Settings = Depends(get_settings),
) -> None:
    """Compare the provided header value with the configured key."""
    # Fail closed: an empty/misconfigured key must never authenticate.
    if not settings.internal_api_key:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Internal API key is not configured",
        )
    provided = request.headers.get(INTERNAL_KEY_HEADER, "")
    # Compare bytes: header values may contain non-ASCII characters after
    # latin-1 decoding, which breaks str-based compare_digest with a TypeError.
    if not secrets.compare_digest(
        provided.encode("utf-8"), settings.internal_api_key.encode("utf-8")
    ):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid or missing internal API key",
        )
