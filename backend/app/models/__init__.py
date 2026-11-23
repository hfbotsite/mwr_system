"""ORM models package. Importing it registers all tables on Base.metadata."""

from app.models.base import Base, TimestampMixin
from app.models.identity import (
    Interest,
    Permission,
    Role,
    Session,
    TelegramAccount,
    User,
    UserInterest,
    UserRole,
    role_permissions,
)

__all__ = [
    "Base",
    "TimestampMixin",
    "User",
    "TelegramAccount",
    "Role",
    "Permission",
    "role_permissions",
    "UserRole",
    "Interest",
    "UserInterest",
    "Session",
]
