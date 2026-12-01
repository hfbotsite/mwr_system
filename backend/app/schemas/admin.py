"""Web Admin API schemas (MVP-007)."""

from datetime import datetime

from pydantic import BaseModel, ConfigDict, Field

from app.schemas.registration import RegistrationSummaryOut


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
    users_total: int
    users_new_7d: int
    leads_personal: int
    leads_central: int
    leads_central_unassigned: int | None = None
    teams_total: int
    share_links_active: int
    consultations_total: int
