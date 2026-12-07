"""Pydantic v2 schemas for the identity module."""

from datetime import datetime
from typing import Literal, Optional

from pydantic import BaseModel, ConfigDict, EmailStr, Field, field_validator

INTEREST_SOURCES = ("bot", "mini_app", "admin")

# Account status (owner decision 2026-12-01, D-030). A non-active account
# cannot sign in and its sessions stop resolving on the next request —
# enforced in api/v1/auth.py, services/miniapp.py and core/auth.py;
# PATCH /users/{id}/status revokes the live sessions when it leaves "active".
UserStatus = Literal["active", "blocked", "archived"]


class TelegramAccountIn(BaseModel):
    telegram_user_id: int
    username: Optional[str] = Field(default=None, max_length=64)
    first_name: Optional[str] = Field(default=None, max_length=255)
    last_name: Optional[str] = Field(default=None, max_length=255)
    language_code: Optional[str] = Field(default=None, max_length=8)


class TelegramAccountOut(BaseModel):
    """Out-bound telegram account representation (review MVP-001 P2 fix)."""

    telegram_user_id: int
    username: Optional[str] = None
    first_name: Optional[str] = None
    last_name: Optional[str] = None
    language_code: Optional[str] = None
    is_primary: bool
    authenticated_at: Optional[datetime] = None


class InterestIn(BaseModel):
    code: str = Field(min_length=1, max_length=32)
    source: str = Field(default="admin")


class UserCreate(BaseModel):
    email: Optional[EmailStr] = None
    password: Optional[str] = Field(default=None, min_length=8, max_length=128)
    display_name: Optional[str] = Field(default=None, max_length=255)
    locale: str = Field(default="ru", max_length=8)
    country_code: Optional[str] = Field(default=None, min_length=2, max_length=2)
    telegram_account: Optional[TelegramAccountIn] = None
    role_codes: list[str] = Field(default_factory=list)
    interests: list[InterestIn] = Field(default_factory=list)

    @field_validator("email", mode="before")
    @classmethod
    def normalize_email(cls, value: object) -> object:
        """Trim + lowercase before EmailStr validation (deterministic storage)."""
        if value is None or not isinstance(value, str):
            return value
        return value.strip().lower()

    @field_validator("country_code", mode="before")
    @classmethod
    def normalize_country_code(cls, value: object) -> object:
        """Trim + uppercase, mirroring the bot/Mini App write path — keeps
        the geo aggregates in one bucket per country (gate review MVP-015)."""
        if value is None or not isinstance(value, str):
            return value
        return value.strip().upper()


class LoginIn(BaseModel):
    email: EmailStr
    password: str = Field(min_length=1, max_length=128)

    @field_validator("email", mode="before")
    @classmethod
    def normalize_email(cls, value: object) -> object:
        if not isinstance(value, str):
            return value
        return value.strip().lower()


class TokenOut(BaseModel):
    access_token: str
    expires_at: datetime


class MeOut(BaseModel):
    id: int
    email: Optional[EmailStr]
    display_name: Optional[str]
    roles: list[str] = []
    permissions: list[str] = []


class RoleOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    code: str
    name_en: Optional[str]
    name_ru: Optional[str]
    is_system: bool = True
    users_count: int = 0
    permissions: list[str] = []


class UserOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    email: Optional[EmailStr]
    display_name: Optional[str]
    locale: str
    status: str
    telegram_accounts: list[TelegramAccountOut] = []
    roles: list[str] = []
    interests: list[str] = []
    # Personal MWR Life referral URL (D-044) — public business link.
    mwr_ref_url: Optional[str] = None


class RoleCreate(BaseModel):
    """Role — an organizational group or a system role; permissions are
    optional (D-032). Name limits match ``roles.name_ru`` / ``name_en``
    (String(64)): a longer value fails on PostgreSQL, but not on SQLite."""

    code: str = Field(min_length=2, max_length=32, pattern=r"^[a-z][a-z0-9_-]{1,31}$")
    name_ru: str = Field(min_length=1, max_length=64)
    name_en: str = Field(min_length=1, max_length=64)
    permissions: list[str] = Field(default_factory=list, max_length=64)
    is_system: bool = False


class RolePatch(BaseModel):
    name_ru: str = Field(min_length=1, max_length=64)
    name_en: str = Field(min_length=1, max_length=64)
    permissions: list[str] = Field(max_length=64)


class UserStatusIn(BaseModel):
    """PATCH /users/{id}/status payload (D-030)."""

    status: UserStatus


class UserStatusOut(BaseModel):
    user_id: int
    status: UserStatus
