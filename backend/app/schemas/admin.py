"""Web Admin API schemas (MVP-007)."""

from datetime import datetime

from pydantic import BaseModel, ConfigDict, Field

from app.schemas.registration import RegistrationSummaryOut


class UserTeamEntry(BaseModel):
    """One active team membership of a user (GET /users rows)."""

    team_id: int
    name: str
    team_role: str


class UserListItem(BaseModel):
    """One row of the scoped user list (GET /users)."""

    model_config = ConfigDict(from_attributes=True)

    id: int
    email: str | None = None
    # Telegram @nickname (without @) when the user is linked via the bot —
    # the public identifier; email stays the staff/CRM identifier.
    telegram_username: str | None = None
    roles: list[str] = []
    display_name: str | None = None
    locale: str
    country_code: str | None = None
    status: str
    created_at: datetime
    # Current team memberships (D-039): team_id/name/team_role for the
    # «Команда» column on the Users page; empty when the user is in no team.
    teams: list[UserTeamEntry] = []
    # Personal MWR Life referral URL (D-044) — a public business link,
    # shown to staff for management.
    mwr_ref_url: str | None = None


class UserMwrRefIn(BaseModel):
    """PATCH /users/{id}/mwr-ref-url: the personal MWR Life referral URL;
    null clears it."""

    url: str | None = Field(default=None, max_length=500)


class UserMwrRefOut(BaseModel):
    user_id: int
    mwr_ref_url: str | None = None


class UserListOut(BaseModel):
    total: int
    items: list[UserListItem]


class RoleAssignIn(BaseModel):
    role_code: str = Field(min_length=1, max_length=32)


class UserIntentMini(BaseModel):
    code: str
    name_en: str
    name_ru: str
    source: str
    confidence: float | None = None
    created_at: datetime


class ConsentMini(BaseModel):
    consent_type_code: str
    granted: bool
    changed_at: datetime | None = None


class AdminUserFullOut(BaseModel):
    """Aggregated user card for the Web Admin CRM view (GET /users/{id}/full)."""

    profile: dict  # UserOut payload (telegram accounts included)
    roles: list[str]
    intents: list[UserIntentMini]
    registration: RegistrationSummaryOut
    consents: list[ConsentMini]


class AdminStatsOut(BaseModel):
    """Dashboard counters (GET /admin/stats).

    ``scope`` is 'global' (owner / service) or 'team' (team_manager).
    ``leads_central_unassigned`` is the size of the centralized pool and is
    reported only for the global scope — team managers see central leads
    only after assignment (LEAD_MANAGEMENT.md).
    """

    scope: str
    # Display period (owner request 05.12.2026, D-038): 7/30 days or 0 =
    # all time. Applies to the *-new counters and bot_returns below.
    period_days: int = 7
    users_total: int
    users_new: int
    leads_personal: int
    leads_central: int
    leads_central_unassigned: int | None = None
    teams_total: int
    share_links_active: int
    bot_returns: int = 0
    consultations_total: int
    consultations_new: int = 0
    consultations_open: int = 0  # D-052: still waiting for an employee
    # Registrations awaiting manual confirmation (awaiting_confirmation)
    # — the actionable part of the consultations story (D-038).
    consultations_pending: int = 0
