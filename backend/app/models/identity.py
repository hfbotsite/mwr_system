"""Identity module: unified user model, roles, permissions, interests.

Implements "one person — one primary record, multiple roles and interests"
(BUSINESS_REQUIREMENTS §1.6; DATABASE_DESIGN §2 Identity group).
Only portable cross-database types are used here (no PostGIS types).
"""

from datetime import datetime
from typing import Optional

from sqlalchemy import (
    BigInteger,
    Boolean,
    Column,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    JSON,
    String,
    Table,
    func,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.models.base import Base, TimestampMixin

BIGINT_PK = BigInteger().with_variant(Integer(), "sqlite")

# Association table role <-> permission (no dedicated ORM class needed).
# FK columns that are NOT the leading column of the table's PK get explicit
# indexes (names kept in sync with migration 0003).
role_permissions = Table(
    "role_permissions",
    Base.metadata,
    Column(
        "role_id",
        BigInteger().with_variant(Integer(), "sqlite"),
        ForeignKey("roles.id", ondelete="RESTRICT"),
        primary_key=True,
    ),
    Column(
        "permission_id",
        BigInteger().with_variant(Integer(), "sqlite"),
        ForeignKey("permissions.id", ondelete="RESTRICT"),
        primary_key=True,
    ),
    Index("ix_role_permissions_permission", "permission_id"),
)


class User(TimestampMixin, Base):
    __tablename__ = "users"

    id: Mapped[int] = mapped_column(BIGINT_PK, primary_key=True)
    email: Mapped[Optional[str]] = mapped_column(
        String(255), unique=True, nullable=True
    )
    password_hash: Mapped[Optional[str]] = mapped_column(
        String(255), nullable=True
    )
    display_name: Mapped[Optional[str]] = mapped_column(
        String(255), nullable=True
    )
    locale: Mapped[str] = mapped_column(String(8), nullable=False, default="ru")
    country_code: Mapped[Optional[str]] = mapped_column(String(2), nullable=True)
    status: Mapped[str] = mapped_column(String(16), nullable=False, default="active")
    # The staff member's personal MWR Life referral URL (D-044): used to
    # make the «MWR Life» mention in the attribution line clickable and to
    # expand the [[MWR]] token in article bodies. Nullable — without it the
    # mentions stay plain text (no cross-user fallback: referral credit
    # must follow the author).
    mwr_ref_url: Mapped[Optional[str]] = mapped_column(String(500), nullable=True)

    telegram_accounts: Mapped[list["TelegramAccount"]] = relationship(
        back_populates="user", lazy="selectin", passive_deletes=True
    )
    roles: Mapped[list["Role"]] = relationship(
        secondary="user_roles",
        primaryjoin="User.id == UserRole.user_id",
        secondaryjoin="Role.id == UserRole.role_id",
        lazy="selectin",
    )
    interests: Mapped[list["Interest"]] = relationship(
        secondary="user_interests", lazy="selectin"
    )


class TelegramAccount(Base):
    __tablename__ = "telegram_accounts"
    __table_args__ = (Index("ix_tg_accounts_user", "user_id"),)

    id: Mapped[int] = mapped_column(BIGINT_PK, primary_key=True)
    user_id: Mapped[int] = mapped_column(
        ForeignKey("users.id", ondelete="RESTRICT"), nullable=False
    )
    telegram_user_id: Mapped[int] = mapped_column(
        BigInteger, unique=True, nullable=False
    )
    username: Mapped[Optional[str]] = mapped_column(String(64), nullable=True)
    first_name: Mapped[Optional[str]] = mapped_column(String(255), nullable=True)
    last_name: Mapped[Optional[str]] = mapped_column(String(255), nullable=True)
    language_code: Mapped[Optional[str]] = mapped_column(String(8), nullable=True)
    is_primary: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    authenticated_at: Mapped[Optional[datetime]] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )

    user: Mapped[User] = relationship(back_populates="telegram_accounts")


class Role(Base):
    __tablename__ = "roles"

    id: Mapped[int] = mapped_column(BIGINT_PK, primary_key=True)
    code: Mapped[str] = mapped_column(String(32), unique=True, nullable=False)
    name_en: Mapped[Optional[str]] = mapped_column(String(64), nullable=True)
    name_ru: Mapped[Optional[str]] = mapped_column(String(64), nullable=True)
    is_system: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)

    permissions: Mapped[list["Permission"]] = relationship(
        secondary=role_permissions, lazy="selectin"
    )


class Permission(Base):
    __tablename__ = "permissions"

    id: Mapped[int] = mapped_column(BIGINT_PK, primary_key=True)
    code: Mapped[str] = mapped_column(String(64), unique=True, nullable=False)


class UserRole(Base):
    __tablename__ = "user_roles"
    # user_id is the leading PK column (implicitly indexed); role_id needs
    # an explicit index for role-based lookups.
    __table_args__ = (Index("ix_user_roles_role", "role_id"),)

    user_id: Mapped[int] = mapped_column(
        ForeignKey("users.id", ondelete="RESTRICT"), primary_key=True
    )
    role_id: Mapped[int] = mapped_column(
        ForeignKey("roles.id", ondelete="RESTRICT"), primary_key=True
    )
    assigned_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )
    assigned_by: Mapped[Optional[int]] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )


class Interest(Base):
    __tablename__ = "interests"

    id: Mapped[int] = mapped_column(BIGINT_PK, primary_key=True)
    code: Mapped[str] = mapped_column(String(32), unique=True, nullable=False)
    name_en: Mapped[Optional[str]] = mapped_column(String(64), nullable=True)
    name_ru: Mapped[Optional[str]] = mapped_column(String(64), nullable=True)


class UserInterest(Base):
    __tablename__ = "user_interests"
    # user_id is the leading PK column (implicitly indexed); interest_id needs
    # an explicit index for interest-based lookups.
    __table_args__ = (Index("ix_user_interests_interest", "interest_id"),)

    user_id: Mapped[int] = mapped_column(
        ForeignKey("users.id", ondelete="RESTRICT"), primary_key=True
    )
    interest_id: Mapped[int] = mapped_column(
        ForeignKey("interests.id", ondelete="RESTRICT"), primary_key=True
    )
    source: Mapped[str] = mapped_column(String(16), nullable=False, default="admin")
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )


class Session(Base):
    """Authenticated user session (Web Admin; Mini App later, MVP-006).

    Only the SHA-256 hex digest of the raw bearer token is stored; the raw
    token itself is returned once at login and never persisted
    (ACCESS_CONTROL.md, MVP-001b).
    """

    __tablename__ = "sessions"
    __table_args__ = (Index("ix_sessions_user", "user_id"),)

    id: Mapped[int] = mapped_column(BIGINT_PK, primary_key=True)
    user_id: Mapped[int] = mapped_column(
        ForeignKey("users.id", ondelete="RESTRICT"), nullable=False
    )
    token_hash: Mapped[str] = mapped_column(String(64), unique=True, nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )
    expires_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False
    )
    revoked_at: Mapped[Optional[datetime]] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    user_agent: Mapped[Optional[str]] = mapped_column(String(255), nullable=True)


class BotSurvey(TimestampMixin, Base):
    """D-066 (owner, 08.12.2026): the bot survey that replaced the main
    menu. One row per person: the current question (``step``) and the
    answers ``{step: [option codes]}``. Stored in the database — not in the
    dialog memory — so a returning person resumes where they stopped and
    is never asked the same question again after completing the survey."""

    __tablename__ = "bot_surveys"
    __table_args__ = (Index("ix_bot_surveys_step", "step"),)

    id: Mapped[int] = mapped_column(BIGINT_PK, primary_key=True)
    user_id: Mapped[int] = mapped_column(
        BIGINT_PK, ForeignKey("users.id", ondelete="CASCADE"), nullable=False, unique=True
    )
    step: Mapped[str] = mapped_column(String(32), nullable=False)
    answers: Mapped[dict] = mapped_column(JSON, nullable=False, default=dict)
    completed_at: Mapped[Optional[datetime]] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    # D-068: when the person pressed «Изучить подробности» (the channel
    # link). By the owner's rule (09.12.2026) this press counts as
    # «Подписался на канал» in the CRM; the subscription itself is not
    # verified — Telegram does not tell the bot about subscribers.
    channel_opened_at: Mapped[Optional[datetime]] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    # D-069: the bot (an administrator of the channel) asked Telegram and
    # got confirmation that the person is in the channel. Only this makes
    # the lead «Подписался на канал».
    channel_subscribed_at: Mapped[Optional[datetime]] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
