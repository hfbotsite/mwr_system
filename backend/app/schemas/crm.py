"""Pydantic v2 schemas for the CRM module (teams, leads, funnels)."""

from datetime import date, datetime
from typing import Literal, Optional

from pydantic import BaseModel, ConfigDict, Field

from app.schemas.registration import SurveyAnswerOut

TeamRole = Literal["manager", "partner"]
LeadType = Literal["personal", "central"]
FunnelType = Literal["customer", "partner"]


# --- Teams -----------------------------------------------------------------


class TeamCreate(BaseModel):
    name: str = Field(min_length=1, max_length=120)
    # Only honored for service principals (bot/workers); user principals
    # always own the teams they create.
    owner_user_id: Optional[int] = None


class TeamMemberAdd(BaseModel):
    user_id: int
    team_role: TeamRole


class TeamMembershipOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    team_id: int
    user_id: int
    team_role: str
    joined_at: datetime


class TeamOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    name: str
    owner_user_id: Optional[int] = None
    created_at: datetime
    updated_at: datetime


class TeamDetailOut(TeamOut):
    members: list[TeamMembershipOut] = []


class TeamMemberOverviewOut(BaseModel):
    """One member row of the team overview (GET /teams/overview, D-040):
    membership facts + personal productivity counters."""

    user_id: int
    name: str | None = None
    team_role: str
    personal_leads: int = 0
    posts_published: int = 0  # delivered publications authored in the window
    overdue_tasks: int = 0
    earliest_overdue_date: date | None = None


class TeamOverviewOut(BaseModel):
    """One team row of the team overview (GET /teams/overview, D-040).
    The leader is the member with team_role='manager' (D-040 amendment,
    owner decision 05.12.2026) — NOT the technical creator field."""

    team_id: int
    name: str
    leader_user_id: int | None = None
    leader_name: str | None = None
    members: list[TeamMemberOverviewOut] = []


# --- Leads -----------------------------------------------------------------


class LeadCreate(BaseModel):
    type: LeadType
    # Person behind the lead; linked at conversion (identity-resolution is a
    # future task) — nullable by design (DATABASE_DESIGN §2 CRM).
    user_id: Optional[int] = None
    assigned_user_id: Optional[int] = None


class LeadAssign(BaseModel):
    user_id: int


class LeadBulkDelete(BaseModel):
    """D-073: ids of the leads to delete in one action."""

    ids: list[int] = Field(min_length=1, max_length=1000)


class LeadOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    type: str
    user_id: Optional[int] = None
    assigned_user_id: Optional[int] = None
    assigned_at: Optional[datetime] = None
    created_by: Optional[int] = None
    created_at: datetime
    updated_at: datetime
    # Readability fields (D-041): resolved names and the assignee's team
    # names; None/[] for endpoints that return the bare ORM row.
    user_name: Optional[str] = None
    # D-075: the person's language and country (the country name in
    # Russian); None while the person has not gone through the onboarding.
    user_locale: Optional[str] = None
    user_country_name: Optional[str] = None
    assigned_user_name: Optional[str] = None
    assigned_user_teams: list[str] = []
    # Current stage of the lead's person in the CUSTOMER funnel (D-042):
    # the latest user_funnel_stage_history record; None when the lead has
    # no linked user or no stage history yet.
    stage_code: Optional[str] = None
    stage_name_ru: Optional[str] = None
    # D-052: interests the person chose in the bot (Russian names,
    # earliest first) and whether a consultation request is open.
    interests: list[str] = []
    consultation_open: bool = False
    # D-066 (owner, 09.12.2026): the person's answers to the bot survey —
    # every question under its Russian name; empty when there is no survey.
    survey: list[SurveyAnswerOut] = []
    # D-068/D-069: the bot confirmed through Telegram that the person is in
    # the channel — shown in the CRM as «Подписался на канал».
    channel_subscribed: bool = False
    # D-057: contact line of the person. Telegram handle and email are
    # personal data: filled only for users:read holders. The system
    # collects no phone numbers yet — always None.
    telegram_username: Optional[str] = None
    email: Optional[str] = None
    phone: Optional[str] = None
    # Attribution + qualification (D-043, wave C): the lead's person's
    # latest touch (denormalized source/campaign at touch time) and the
    # INTERIM qualified criterion of D-036 (any fixed intent — the
    # criterion itself is still an open owner question).
    source: Optional[str] = None
    source_campaign: Optional[str] = None
    qualified: bool = False
    qualification_basis: Optional[str] = None


# --- Funnels ---------------------------------------------------------------


class StageOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    funnel_type: str
    code: str
    position: int
    name_en: Optional[str] = None
    name_ru: Optional[str] = None


class StageAppendIn(BaseModel):
    stage_code: str = Field(min_length=1, max_length=40)
    note: Optional[str] = Field(default=None, max_length=2000)


class StageHistoryOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    user_id: int
    funnel_type: str
    stage_code: str
    entered_at: datetime
    note: Optional[str] = None
    changed_by: Optional[int] = None
