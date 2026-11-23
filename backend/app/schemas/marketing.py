"""Pydantic v2 schemas for share links (MVP-004, D-015)."""

from datetime import datetime
from typing import Literal, Optional

from pydantic import BaseModel, Field

LinkSource = Literal[
    "instagram",
    "facebook",
    "tiktok",
    "youtube",
    "telegram",
    "seo",
    "forum",
    "other",
]
LinkReferrerType = Literal["partner", "user", "system"]
DestinationFunnel = Literal["customer", "partner"]
# Only the platform locales (bot texts are RU/EN only, texts.py LOCALES);
# anything else would silently produce an English-locale user anyway.
LinkLanguage = Literal["ru", "en"]


class ShareLinkCreate(BaseModel):
    source: LinkSource
    campaign: Optional[str] = Field(default=None, max_length=80)
    ad_group: Optional[str] = Field(default=None, max_length=80)
    creative: Optional[str] = Field(default=None, max_length=80)
    language: Optional[LinkLanguage] = None
    destination_funnel: Optional[DestinationFunnel] = None
    referrer_type: LinkReferrerType
    # Required for referrer_type='partner' (the lead owner); optional for
    # 'user'; not used for 'system'.
    referrer_user_id: Optional[int] = None
    referrer_handle: Optional[str] = Field(default=None, max_length=64)
    post: Optional[str] = Field(default=None, max_length=120)


class ShareLinkUpdate(BaseModel):
    # Soft deactivation only: campaign fields are immutable after creation
    # so recorded touch events stay interpretable (ATTRIBUTION_MODEL).
    is_active: bool


class ShareLinkOut(BaseModel):
    id: int
    code: str
    url: str
    source: str
    campaign: Optional[str] = None
    ad_group: Optional[str] = None
    creative: Optional[str] = None
    language: Optional[str] = None
    destination_funnel: Optional[str] = None
    referrer_type: str
    referrer_user_id: Optional[int] = None
    referrer_handle: Optional[str] = None
    post: Optional[str] = None
    is_active: bool
    created_by: Optional[int] = None
    created_at: datetime
