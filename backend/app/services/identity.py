"""Identity services: bootstrap operations shared by CLI and (future) API.

``create_owner`` bootstraps the first owner account. It is intentionally a
service function (not an endpoint): owner creation happens on the server via
CLI, and registration/membership confirmation stays manual in CRM per
AGENTS.md invariant 8.
"""

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.security import hash_password
from app.models.identity import Role, User, UserRole

OWNER_ROLE_CODE = "owner"
OWNER_ROLE = {"code": OWNER_ROLE_CODE, "name_en": "Owner", "name_ru": "Владелец"}


def normalize_email(email: str) -> str:
    """Trim and lowercase an email for deterministic storage/lookup."""
    return email.strip().lower()


async def _ensure_owner_role(session: AsyncSession) -> Role:
    """Insert-if-missing the system owner role and return it."""
    role = (
        await session.execute(select(Role).where(Role.code == OWNER_ROLE_CODE))
    ).scalar_one_or_none()
    if role is None:
        role = Role(is_system=True, **OWNER_ROLE)
        session.add(role)
        await session.flush()
    return role


async def create_owner(session: AsyncSession, email: str, password: str) -> User:
    """Create the owner user (user + owner role + password hash).

    Raises ``ValueError`` when a user with this email already exists (the
    CLI maps it to a 409-style error message; API layer would map to HTTP
    409).
    """
    normalized = normalize_email(email)
    existing = (
        await session.execute(select(User).where(User.email == normalized))
    ).scalar_one_or_none()
    if existing is not None:
        raise ValueError(f"User with email {normalized} already exists")

    role = await _ensure_owner_role(session)
    user = User(
        email=normalized,
        password_hash=hash_password(password),
        display_name=None,
        locale="ru",
        status="active",
    )
    session.add(user)
    await session.flush()
    session.add(UserRole(user_id=user.id, role_id=role.id))
    await session.commit()
    return user
