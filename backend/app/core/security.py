"""Internal service-to-service authentication.

# Placeholder until ACCESS_CONTROL.md is filled (see DECISION_LOG tech item 4)

This is a deliberate, time-boxed placeholder: a single shared key sent in the
``X-Internal-Key`` header. It is NOT the final authentication scheme for
human-facing clients; it will be replaced by the RBAC/access design once
ACCESS_CONTROL.md is filled in.
"""

import hashlib
import secrets
from typing import AsyncIterator

from fastapi import Depends, HTTPException, Request, status

from app.core.config import Settings, get_settings

INTERNAL_KEY_HEADER = "X-Internal-Key"


def hash_password(password: str) -> str:
    """Hash a password with PBKDF2-SHA256 (stdlib; no extra dependency).

    Only used for the optional Web Admin password field; bot users have
    no password at all.
    """
    salt = secrets.token_hex(16)
    digest = hashlib.pbkdf2_hmac(
        "sha256", password.encode("utf-8"), bytes.fromhex(salt), 100_000
    )
    return f"pbkdf2_sha256${salt}${digest.hex()}"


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


async def internal_key_auth(
    request: Request,
    settings: Settings = Depends(get_settings),
) -> AsyncIterator[None]:
    """Dependency used by all /api/v1 routers."""
    verify_internal_key(request, settings)
    yield None
