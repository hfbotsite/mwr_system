"""Pydantic v2 schemas for the notification outbox (MVP-004)."""

from datetime import datetime
from typing import Optional

from pydantic import BaseModel, Field


class NotificationSend(BaseModel):
    user_id: int
    # Telegram's outgoing message cap is 4096 chars; the column holds 4000.
    text: str = Field(min_length=1, max_length=4000)


class NotificationOut(BaseModel):
    id: int
    user_id: int
    text: str
    status: str
    error: Optional[str] = None
    created_at: datetime
    sent_at: Optional[datetime] = None
