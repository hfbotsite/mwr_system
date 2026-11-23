"""Pydantic v2 schemas for the countries reference (MVP-004)."""

from datetime import datetime
from typing import Annotated, Literal, Optional

from pydantic import BaseModel, ConfigDict, Field

CountryCode = Annotated[str, Field(min_length=2, max_length=2, pattern=r"^[A-Z]{2}$")]
MwrAvailability = Literal["available", "unavailable", "unknown"]
PromotionStatus = Literal[
    "research",
    "approved_for_promotion",
    "test_market",
    "restricted",
    "disabled",
]
AdvertisingStatus = Literal["allowed", "restricted", "prohibited"]


class CountryCreate(BaseModel):
    code: CountryCode
    name_en: str = Field(min_length=1, max_length=80)
    name_ru: str = Field(min_length=1, max_length=80)
    supported_languages: Optional[str] = Field(default=None, max_length=60)
    mwr_availability: MwrAvailability = "unknown"
    promotion_status: PromotionStatus = "approved_for_promotion"
    market_priority: Optional[int] = None
    legal_restrictions: Optional[str] = Field(default=None, max_length=255)
    advertising_status: AdvertisingStatus = "allowed"
    notes: Optional[str] = Field(default=None, max_length=500)


class CountryUpdate(BaseModel):
    name_en: Optional[str] = Field(default=None, min_length=1, max_length=80)
    name_ru: Optional[str] = Field(default=None, min_length=1, max_length=80)
    supported_languages: Optional[str] = Field(default=None, max_length=60)
    mwr_availability: Optional[MwrAvailability] = None
    promotion_status: Optional[PromotionStatus] = None
    market_priority: Optional[int] = None
    legal_restrictions: Optional[str] = Field(default=None, max_length=255)
    advertising_status: Optional[AdvertisingStatus] = None
    notes: Optional[str] = Field(default=None, max_length=500)


class CountryOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    code: str
    name_en: str
    name_ru: str
    supported_languages: Optional[str] = None
    mwr_availability: str
    promotion_status: str
    market_priority: Optional[int] = None
    legal_restrictions: Optional[str] = None
    advertising_status: str
    notes: Optional[str] = None
    created_at: datetime
    updated_at: datetime
