"""CRM module: teams, team memberships, leads, funnels (MVP-002).

Business rules come from BUSINESS_REQUIREMENTS §2–§5 (funnel stages,
Personal/Central leads, roles) and DATABASE_DESIGN §2 (CRM / Team / Funnels
groups). Portability rules apply: only cross-database types, server-side
timestamps via CURRENT_TIMESTAMP.

Append-only invariant (AGENTS.md): ``UserFunnelStageHistory`` rows are never
updated or deleted through the API — a wrong stage is corrected by appending
a new record.
"""

from datetime import datetime
from typing import Optional

from sqlalchemy import (
    DateTime,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
    func,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.models.base import Base, TimestampMixin
from app.models.identity import BIGINT_PK

TEAM_ROLES = ("manager", "partner")
LEAD_TYPES = ("personal", "central")
FUNNEL_TYPES = ("customer", "partner")


class Team(TimestampMixin, Base):
    """A team within the logical access hierarchy (Owner → Manager → Partners).

    ``owner_user_id`` is the team's owning partner; it is nullable because a
    trusted internal service may create a team before an owning user is
    assigned (service principals have no personal profile). The project
    owner role always retains full access regardless of this field.
    """

    __tablename__ = "teams"
    __table_args__ = (Index("ix_teams_owner_user", "owner_user_id"),)

    id: Mapped[int] = mapped_column(BIGINT_PK, primary_key=True)
    name: Mapped[str] = mapped_column(String(120), nullable=False)
    owner_user_id: Mapped[Optional[int]] = mapped_column(
        ForeignKey("users.id", ondelete="RESTRICT"), nullable=True
    )

    members: Mapped[list["TeamMembership"]] = relationship(back_populates="team")


class TeamMembership(Base):
    """Membership of a user in a team with a team-scoped role.

    This is the logical access model only — NOT the MWR Life compensation
    plan structure (BUSINESS_REQUIREMENTS §5, ТЗ §9.2).
    """

    __tablename__ = "team_memberships"
    __table_args__ = (
        UniqueConstraint("team_id", "user_id", name="uq_team_memberships_team_user"),
        Index("ix_team_memberships_team", "team_id"),
        Index("ix_team_memberships_user", "user_id"),
    )

    id: Mapped[int] = mapped_column(BIGINT_PK, primary_key=True)
    team_id: Mapped[int] = mapped_column(
        ForeignKey("teams.id", ondelete="RESTRICT"), nullable=False
    )
    user_id: Mapped[int] = mapped_column(
        ForeignKey("users.id", ondelete="RESTRICT"), nullable=False
    )
    team_role: Mapped[str] = mapped_column(String(16), nullable=False)
    joined_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )

    team: Mapped[Team] = relationship(back_populates="members")


class Lead(TimestampMixin, Base):
    """Lead: Personal (owned by a specific partner) or Central (shared pool).

    ``user_id`` is nullable on purpose: the person behind a lead is linked
    when the lead is converted, via identity-resolution (DATABASE_DESIGN §2
    CRM group; future task). ``assigned_user_id`` is mandatory for personal
    leads (the owning partner) and optional for central leads until they are
    distributed manually (MVP-002; automated rules — LEAD_DISTRIBUTION.md,
    future task).
    """

    __tablename__ = "leads"
    __table_args__ = (
        Index("ix_leads_user", "user_id"),
        Index("ix_leads_assigned_user", "assigned_user_id"),
    )

    id: Mapped[int] = mapped_column(BIGINT_PK, primary_key=True)
    type: Mapped[str] = mapped_column(String(16), nullable=False)
    user_id: Mapped[Optional[int]] = mapped_column(
        ForeignKey("users.id", ondelete="RESTRICT"), nullable=True
    )
    assigned_user_id: Mapped[Optional[int]] = mapped_column(
        ForeignKey("users.id", ondelete="RESTRICT"), nullable=True
    )
    assigned_at: Mapped[Optional[datetime]] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    created_by: Mapped[Optional[int]] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )


class FunnelStage(Base):
    """Reference row of a funnel stage (BUSINESS_REQUIREMENTS §2–§3).

    Seeded from ``app.models.seed.FUNNEL_STAGES``: customer funnel — 8
    stages (D-074), partner funnel — 9 stages. Unique per (funnel_type, code).
    """

    __tablename__ = "funnel_stages"
    __table_args__ = (
        UniqueConstraint("funnel_type", "code", name="uq_funnel_stages_type_code"),
    )

    id: Mapped[int] = mapped_column(BIGINT_PK, primary_key=True)
    funnel_type: Mapped[str] = mapped_column(String(16), nullable=False)
    code: Mapped[str] = mapped_column(String(40), nullable=False)
    position: Mapped[int] = mapped_column(Integer, nullable=False)
    name_en: Mapped[Optional[str]] = mapped_column(String(64), nullable=True)
    name_ru: Mapped[Optional[str]] = mapped_column(String(64), nullable=True)


class UserFunnelStageHistory(Base):
    """Append-only funnel stage history (DATABASE_DESIGN §1.3).

    No UPDATE/DELETE endpoints exist for this table; correcting a stage is a
    new record. ``changed_by`` is NULL for trusted service principals (bot,
    workers), which have no personal profile.
    """

    __tablename__ = "user_funnel_stage_history"
    __table_args__ = (
        Index("ix_ufsh_user_funnel", "user_id", "funnel_type"),
        Index("ix_ufsh_user", "user_id"),
    )

    id: Mapped[int] = mapped_column(BIGINT_PK, primary_key=True)
    user_id: Mapped[int] = mapped_column(
        ForeignKey("users.id", ondelete="RESTRICT"), nullable=False
    )
    funnel_type: Mapped[str] = mapped_column(String(16), nullable=False)
    stage_code: Mapped[str] = mapped_column(String(40), nullable=False)
    entered_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )
    note: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    changed_by: Mapped[Optional[int]] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
