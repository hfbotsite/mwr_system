"""Content Intelligence API schemas (MVP-008)."""

from datetime import date, datetime, time
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

from app.schemas.registration import RegistrationSummaryOut  # noqa: F401  (re-exported for admin card reuse)


class SourceIn(BaseModel):
    code: str = Field(min_length=2, max_length=32)
    name: str = Field(min_length=1, max_length=120)
    kind: str = Field(default="rss", pattern="^(rss|manual)$")
    url: str | None = Field(default=None, max_length=500)
    language: str | None = Field(default=None, max_length=8)


class SourcePatch(BaseModel):
    name: str | None = Field(default=None, max_length=120)
    is_active: bool | None = None


class SourceOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    code: str
    name: str
    kind: str
    url: str | None
    language: str | None
    is_active: bool


class ItemIn(BaseModel):
    title: str = Field(min_length=1, max_length=500)
    body_text: str = Field(min_length=1)
    language: str | None = Field(default=None, max_length=8)
    external_url: str | None = Field(default=None, max_length=1000)


class ItemOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    source_id: int | None
    external_url: str | None
    title: str
    body_text: str
    language: str | None
    topic: str | None
    audience: str | None
    status: str
    # D-044: the creator's personal MWR Life referral URL — the preview
    # expands the [[MWR]] token with it. Populated by the DETAIL endpoint
    # only (from_attributes leaves None elsewhere).
    creator_mwr_ref_url: str | None = None


class ItemListOut(BaseModel):
    total: int
    items: list[ItemOut]


class ClassifyOut(BaseModel):
    topic: str | None
    audience: str | None
    status: str


class TranslationIn(BaseModel):
    language: str = Field(pattern="^(ru|en)$")
    title: str = Field(min_length=1, max_length=500)
    body_text: str = Field(min_length=1)


class TranslationOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    content_item_id: int
    language: str
    title: str
    body_text: str
    status: str



class TranslationListOut(BaseModel):
    total: int
    items: list[TranslationOut]


class MediaIn(BaseModel):
    file_key: str = Field(min_length=1, max_length=255)
    rights_status: str = Field(default="unknown", pattern="^(unknown|confirmed|denied)$")
    rights_note: str | None = Field(default=None, max_length=255)


class MediaPatch(BaseModel):
    rights_status: str | None = Field(
        default=None, pattern="^(unknown|confirmed|denied)$"
    )
    rights_note: str | None = Field(default=None, max_length=255)


class MediaOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    content_item_id: int | None
    file_key: str
    rights_status: str
    rights_note: str | None
    kind: str = "photo"  # D-061
    language: str | None = None


class ChannelIn(BaseModel):
    code: str = Field(min_length=2, max_length=32)
    kind: str = Field(default="telegram", pattern="^telegram$")
    chat_id: str = Field(min_length=1, max_length=64)
    language: str | None = Field(default=None, max_length=8)


class ChannelOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    code: str
    kind: str
    chat_id: str
    language: str | None
    is_active: bool
    # Daily delivery window (UTC); None/None = round-the-clock (MVP-016).
    publish_from: time | None = None
    publish_to: time | None = None


class ChannelWindowPatch(BaseModel):
    """Daily delivery window (MVP-016). Both bounds must be set together
    (None/None clears the window = round-the-clock); from < to (UTC)."""

    publish_from: time
    publish_to: time

    @model_validator(mode="after")
    def check_window(self) -> "ChannelWindowPatch":
        if self.publish_from >= self.publish_to:
            raise ValueError("publish_from must be earlier than publish_to (UTC)")
        return self


class PublicationIn(BaseModel):
    content_item_id: int
    translation_id: int | None = None
    channel_id: int
    mode: str = Field(pattern="^(auto|conditional|manual_review)$")
    # CTA deep link (D-035 Этап C): optional call-to-action line appended to
    # the delivered message with a campaign share link back to the bot.
    cta_text: str | None = Field(default=None, max_length=120)


class PublicationOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    content_item_id: int
    translation_id: int | None
    channel_id: int
    mode: str
    status: str
    blocked_reason: str | None
    published_message_id: str | None
    published_at: datetime | None
    cta_text: str | None = None
    cta_returns: int = 0  # TouchEvents through the CTA share link


class PublicationListOut(BaseModel):
    total: int
    items: list[PublicationOut]


class PublicationSingleOut(PublicationOut):
    """One publication with its CURRENT status plus the other language's
    pair (D-077): the Studio modal shows the action buttons by this live
    status, not by the possibly stale list the page was rendered with."""

    pair_id: int | None = None
    pair_status: str | None = None


class IngestOut(BaseModel):
    sources: list[dict]


class ClassifyRequest(BaseModel):
    item_id: int


class IngestIn(BaseModel):
    source_id: int | None = None


class AiDraftIn(BaseModel):
    target_language: Literal["ru", "en"]


class AiGenerateIn(BaseModel):
    prompt: str = Field(min_length=3, max_length=1000)
    language: Literal["ru", "en"]


class SchedulerTaskIn(BaseModel):
    """POST /content/scheduler/tasks payload (D-033; assignees D-034)."""

    title: str = Field(min_length=1, max_length=200)
    task_date: date
    task_time: time  # D-065: required for a task created by a person
    note: str | None = Field(default=None, max_length=2000)
    channel_id: int | None = None
    assignee_user_id: int | None = None
    assignee_role_code: str | None = Field(default=None, max_length=32)


class SchedulerTaskPatch(BaseModel):
    """PATCH /content/scheduler/tasks/{id} payload: only provided fields
    change (``note: ""`` clears the note; an explicit ``channel_id`` /
    ``assignee_user_id`` null clears the link)."""

    title: str | None = Field(default=None, min_length=1, max_length=200)
    task_date: date | None = None
    task_time: time | None = None
    note: str | None = Field(default=None, max_length=2000)
    channel_id: int | None = None
    assignee_user_id: int | None = None
    assignee_role_code: str | None = Field(default=None, max_length=32)
    is_done: bool | None = None


class SchedulerTaskOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    title: str
    note: str | None
    task_date: date
    task_time: time | None
    channel_id: int | None
    is_done: bool
    created_at: datetime
    created_by: int | None = None
    assignee_user_id: int | None = None
    assignee_role_code: str | None = None
    assignee_user_name: str | None = None
    assignee_role_name: str | None = None


class SchedulerSummaryOut(BaseModel):
    """Dashboard counters (D-034): my open tasks and the open tasks of the
    subordinates (managed-team members), split by due date: today, until the
    end of the current week (Sunday inclusive), overdue."""

    today_mine: int
    overdue_mine: int
    week_mine: int
    week_subordinates: int
    today_subordinates: int
    overdue_subordinates: int
    has_subordinates: bool
