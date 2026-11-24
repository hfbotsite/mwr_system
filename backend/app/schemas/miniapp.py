"""Pydantic v2 schemas for the Telegram Mini App module (MVP-006):
initData auth, self-service /me/* routes, consents."""

from datetime import datetime
from typing import Literal, Optional

from pydantic import BaseModel, ConfigDict, Field

from app.schemas.registration import RegistrationSummaryOut

SUPPORTED_LOCALES = ("ru", "en")


class MiniAppAuthIn(BaseModel):
    """The raw ``Telegram.WebApp.initData`` string, unmodified."""

    init_data: str = Field(min_length=1, max_length=4096)


class MiniAppUserOut(BaseModel):
    id: int
    display_name: Optional[str] = None
    locale: str
    country_code: Optional[str] = None


class MiniAppAuthOut(BaseModel):
    access_token: str
    expires_at: datetime
    user: MiniAppUserOut


# --- Self-service /me/* -----------------------------------------------------
#
# Every self-service route acts on the AUTHENTICATED user (principal-based,
# no new permissions — ROLES_AND_PERMISSIONS.md untouched). A user principal
# may not target anyone else: a non-matching explicit user_id is a 403. A
# trusted service principal (bot) MUST state the target user_id explicitly,
# otherwise 422 — the same consistency the bot relies on for its scenarios.


class SelfTarget(BaseModel):
    """Optional explicit target for service principals; humans may only
    pass their own id (anything else is rejected server-side)."""

    user_id: Optional[int] = None


class MePatchIn(SelfTarget):
    locale: Optional[Literal["ru", "en"]] = None
    # 2-letter ISO alpha-2; normalized to upper-case server-side, validated
    # against the countries reference and the disabled status (D-004).
    country_code: Optional[str] = Field(default=None, min_length=2, max_length=2)


class MePatchOut(BaseModel):
    id: int
    locale: str
    country_code: Optional[str] = None


class MeIntentOut(BaseModel):
    intent_code: str
    name_en: Optional[str] = None
    name_ru: Optional[str] = None
    source: str
    created_at: datetime


class IntentDeclareIn(SelfTarget):
    intent_code: str = Field(min_length=1, max_length=32)


class ConsultationSelfIn(SelfTarget):
    summary: Optional[str] = Field(default=None, max_length=500)


class ConsentCurrentOut(BaseModel):
    """Current consent state of one type (latest record wins)."""

    granted: bool
    changed_at: Optional[datetime] = None


class ConsentRecordOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    consent_type_code: str
    granted: bool
    source: str
    created_at: datetime


class ConsentSetIn(SelfTarget):
    consent_type: str = Field(min_length=1, max_length=32)
    granted: bool


class UserConsentsOut(BaseModel):
    """Staff view (funnel:read + scope): current state + full history."""

    user_id: int
    consents: dict[str, ConsentCurrentOut]
    history: list[ConsentRecordOut]


class CountryRefOut(BaseModel):
    """Minimal country entry for the Mini App country picker."""

    code: str
    name_en: str
    name_ru: str


class ProfileOut(BaseModel):
    id: int
    locale: str
    country_code: Optional[str] = None
    intents: list[MeIntentOut] = []
    consents: dict[str, ConsentCurrentOut] = {}
    registration_summary: RegistrationSummaryOut
