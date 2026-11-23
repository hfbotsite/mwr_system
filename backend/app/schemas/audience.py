"""Pydantic v2 schemas for intents and AI-result reviews (MVP-005)."""

from datetime import datetime
from typing import Optional

from pydantic import BaseModel, ConfigDict


class IntentOut(BaseModel):
    """One entry of the public five-intent reference."""

    model_config = ConfigDict(from_attributes=True)

    id: int
    code: str
    name_en: Optional[str] = None
    name_ru: Optional[str] = None


class UserIntentOut(BaseModel):
    """The user's current intent (current state, not history)."""

    intent_code: str
    name_en: Optional[str] = None
    name_ru: Optional[str] = None
    source: str
    confidence: Optional[float] = None
    created_at: datetime


class AiReviewOut(BaseModel):
    """Review state of the user's latest journaled intent-detection call."""

    model_config = ConfigDict(from_attributes=True)

    id: int
    task_type: str
    review_status: Optional[str] = None
    confidence: Optional[float] = None
    output_json: Optional[str] = None
    created_at: datetime


class UserIntentsOut(BaseModel):
    user_id: int
    items: list[UserIntentOut]
    last_ai_review: Optional[AiReviewOut] = None
