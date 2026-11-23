"""ORM models package. Importing it registers all tables on Base.metadata."""

from app.models.base import Base, TimestampMixin
from app.models.crm import (
    FunnelStage,
    Lead,
    Team,
    TeamMembership,
    UserFunnelStageHistory,
)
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
from app.models.registration import (
    Consultation,
    MentorAssignment,
    RegistrationVerification,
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
    "Team",
    "TeamMembership",
    "Lead",
    "FunnelStage",
    "UserFunnelStageHistory",
    "Consultation",
    "MentorAssignment",
    "RegistrationVerification",
]
