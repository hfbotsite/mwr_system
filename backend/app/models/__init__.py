"""ORM models package. Importing it registers all tables on Base.metadata."""

from app.models.ai_pipeline import (
    AiPipelineSettings,
    AiRun,
    AiRunStep,
    AiSource,
    AiSourceMedia,
)
from app.models.audience import AiResult, Intent, UserIntent
from app.models.base import Base, TimestampMixin
from app.models.content import (
    CampaignExpense,
    ContentItem,
    ContentPublication,
    ContentSource,
    ContentTranslation,
    MediaAsset,
    PublishingChannel,
    SchedulerTask,
)
from app.models.crm import (
    FunnelStage,
    Lead,
    Team,
    TeamMembership,
    UserFunnelStageHistory,
)
from app.models.geo import Country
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
from app.models.marketing import ShareLink, TouchEvent
from app.models.operations import Notification
from app.models.registration import (
    Consultation,
    MentorAssignment,
    RegistrationVerification,
)
from app.models.security import Consent, ConsentType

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
    "Country",
    "ShareLink",
    "TouchEvent",
    "Notification",
    "Intent",
    "UserIntent",
    "AiResult",
    "Consent",
    "ConsentType",
    "ContentSource",
    "ContentItem",
    "MediaAsset",
    "ContentTranslation",
    "PublishingChannel",
    "ContentPublication",
    "CampaignExpense",
    "SchedulerTask",
]
