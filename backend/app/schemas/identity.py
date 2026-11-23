"""Pydantic v2 schemas for the identity module."""

from typing import Optional

from pydantic import BaseModel, ConfigDict, EmailStr, Field

INTEREST_SOURCES = ("bot", "mini_app", "admin")


class TelegramAccountIn(BaseModel):
    telegram_user_id: int
    username: Optional[str] = Field(default=None, max_length=64)
    first_name: Optional[str] = Field(default=None, max_length=255)
    last_name: Optional[str] = Field(default=None, max_length=255)
    language_code: Optional[str] = Field(default=None, max_length=8)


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


class RoleOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    code: str
    name_en: Optional[str]
    name_ru: Optional[str]


class UserOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    email: Optional[EmailStr]
    display_name: Optional[str]
    locale: str
    status: str
    telegram_accounts: list[TelegramAccountIn] = []
    roles: list[str] = []
    interests: list[str] = []
