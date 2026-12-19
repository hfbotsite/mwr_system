"""Content Intelligence pipeline core (MVP-008).

Deterministic baseline (no external LLM until D-008 is resolved):

* ingestion — RSS fetch via an injectable fetcher (Playwright adapter for
  HTML sources comes later; ADAPTER principle, ТЗ §5.1);
* classification — keyword baseline logged into ``ai_results``
  (model 'content-classifier-v1'), same pattern as the IntentEngine;
* compliance gates (PUBLICATION_GATES.md):
    1. income-claims keyword scan — only Manual Review may carry them;
    2. Independent Distributor attribution required for auto/conditional;
    3. media assets without confirmed rights block auto publication.
* publication modes (ТЗ §4.11): auto / conditional / manual_review.

The caller owns authentication; these functions contain no Telegram I/O
(delivery lives in the bot outbox loop).
"""

import hashlib
import json
import os
import re
import xml.etree.ElementTree as ET
from datetime import date, datetime, timezone
from typing import Any, Awaitable, Callable, Optional

from sqlalchemy import delete, func, or_, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import get_settings
from app.models.audience import AiResult
from app.models.identity import User
from app.models.marketing import ShareLink, TouchEvent
from app.models.content import (
    CampaignExpense,
    ContentItem,
    ContentPublication,
    ContentSource,
    ContentTranslation,
    MediaAsset,
    PublishingChannel,
)
from app.services.media_storage import resolve_media_path

CLASSIFIER_MODEL = "content-classifier-v1"

# Telegram caption limit for photo posts: only this window is actually
# published, so compliance gates that scan the full text must also hold
# inside it (attribution gate below).
TELEGRAM_CAPTION_LIMIT = 1024
# Telegram message limit for text-only posts (delivery must never exceed it,
# otherwise the publication can only end in a failed delivery).
TELEGRAM_MESSAGE_LIMIT = 4096
# Telegram media-group limit (MVP-014): 2–10 photos go out as one group;
# the upload endpoint enforces the same cap per content item.
MAX_PHOTOS_PER_POST = 10

# Gate 1: income-claims scan (INCOME_CLAIMS.md). Only Manual Review may
# carry such material — never auto/conditional.
INCOME_CLAIM_PATTERNS = [
    "гарантированный доход",
    "гарантия дохода",
    "пассивный доход без усилий",
    "быстрый заработок",
    "guaranteed income",
    "guaranteed returns",
    "passive income guarantee",
    "get rich",
]

# Gate 2: attribution marker (BRAND_USAGE_RULES.md — the textual part of the
# INDEPENDENT DISTRIBUTOR attribution; the logo itself is a publishing-time
# asset that must accompany the wording). RU inflections are covered by the
# 'независим' stem (независимый/независимым дистрибьютором …).
ATTRIBUTION_MARKERS = ["independent distributor", "независим"]

# Classification keyword baseline (deterministic; topics from ТЗ §4.11
# 'определение темы, аудитории и типа публикации' + the six editorial
# categories of the channel content model. The THREE
# channel categories are checked FIRST — on equal match counts they win
# over the coarse legacy topics (travel/membership/business), which remain
# as fallback and map onto the three buckets via LEGACY_TOPIC_BUCKET.
TOPIC_KEYWORDS: dict[str, list[str]] = {
    # Channel content model v2 (D-078, owner 19.12.2026):
    # destinations 40 / travel_advantage 25 / partnership 35.
    # The former six buckets (D-078) are merged: hotels and tips folded
    # into destinations (travel ideas), stories into partnership; the trip
    # planning keywords follow the owner's wording into travel_advantage.
    "destinations": ["направлен", "стран", "город", "столиц", "маршрут", "отел", "курорт", "отдых", "тур", "идея", "идеи", "идею", "идеей", "совет", "лайфхак", "чек-лист", "виза", "багаж", "destination", "country", "cities", "routes", "itinerary", "hotel", "resort", "vacation", "holiday", "tips", "checklist", "visa", "luggage"],
    "travel_advantage": ["travel advantage", "членств", "клуб", "подписк", "скидк", "планиров", "membership", "club", "subscription", "discount", "planning"],
    "partnership": ["партнер", "команд", "бизнес", "доход", "заработ", "истори", "опыт", "впечатлен", "отзыв", "дневник", "событ", "меропри", "partner", "team", "income", "stories", "experience", "diary", "event"],
    # Coarse legacy topics (ТЗ §4.11 baseline) — fallback buckets; kept
    # empty: their keywords moved into the channel categories, and old
    # DB rows map onto the current buckets via LEGACY_TOPIC_BUCKET
    # (D-035 Этап D, D-078).
    "travel": ["путешеств", "перелет", "flight", "travel"],
    "membership": [],
    "business": [],
}

AUDIENCE_BY_TOPIC = {
    "destinations": "customer",
    "travel_advantage": "customer",
    "partnership": "partner",
    "travel": "customer",
    "membership": "customer",
    "business": "partner",
}

# Channel content model v2 (D-078, owner 19.12.2026): target editorial
# shares of the channel; the actual mix is analyzed via classifier topics
# (GET /analytics/content-mix). RU labels are owner-facing (UI).
CHANNEL_CONTENT_TARGETS: list[dict[str, object]] = [
    {"category": "destinations", "target_pct": 40, "label_ru": "Направления, отели, отдых, туристические идеи", "label_en": "Destinations, hotels, vacation, travel ideas"},
    {"category": "travel_advantage", "target_pct": 25, "label_ru": "Travel Advantage и возможности платформы, планирование поездок", "label_en": "Travel Advantage and platform opportunities, trip planning"},
    {"category": "partnership", "target_pct": 35, "label_ru": "Партнёрская модель и развитие команды, события клуба, истории путешественников", "label_en": "Partnership model and team building, club events, traveler stories"},
]

# Legacy topics (pre-D-035 coarse topics and the D-035 six-bucket model
# superseded by D-078) map onto the three current buckets, so the
# delivered history keeps counting into the mix.
LEGACY_TOPIC_BUCKET: dict[str, str] = {
    "travel": "destinations",
    "membership": "travel_advantage",
    "business": "partnership",
    # D-078 merges (the old six-bucket rows keep counting):
    "hotels": "destinations",
    "tips": "destinations",
    "stories": "partnership",
}

# Auto-reminders of the channel content model (owner request 05.12.2026,
# D-037): when the delivered mix deviates from the target shares, a task
# for TODAY assigned to the owner role is created in the organizer
# (SchedulerTask). Fire conditions are deliberately conservative:
# below MIN_TOTAL publications in the window the mix is noise, not signal.
MIX_REMINDER_MIN_TOTAL = 5
MIX_REMINDER_UNCAT_PCT = 30.0
MIX_REMINDER_MARKER = "auto-rule:content-mix"


async def generate_mix_reminders(
    session: AsyncSession,
    mix: dict,
    actor_id: int | None,
    today: Optional[date] = None,
) -> list:
    """Create organizer reminders for content-mix deviations (D-037).

    Rules (per window of the mix):
    * a category with target_pct >= 10 whose actual share fell below HALF
      of its target (e.g. partnership 0% at target 10% → «партнёрских
      публикаций мало») — one task per category;
    * uncategorized share above MIX_REMINDER_UNCAT_PCT — ask to classify
      materials in the Studio (the mix depends on classifier topics).

    Dedupe and task shape live in app.services.reminders
    (ensure_owner_task_once): at most ONE task per rule marker per day
    (even a done task blocks re-creation). The day's reminder set is frozen
    by the FIRST fetch that created tasks. Tasks go to the OWNER ROLE (all
    owner users see them in «Задачи мне»); the created_by audit field
    records the principal whose dashboard fetch created the task. The
    task_date uses the server-local date (UTC on the stand)."""
    from app.services.reminders import ensure_owner_task_once

    today = today or date.today()
    total = mix.get("total") or 0
    if total < MIX_REMINDER_MIN_TOTAL:
        return []

    created: list = []
    for row in mix.get("items", []):
        category = row.get("category")
        count = row.get("count") or 0
        actual = row.get("actual_pct") or 0.0
        target = row.get("target_pct") or 0
        if category == "uncategorized":
            if total and (count * 100 / total) > MIX_REMINDER_UNCAT_PCT:
                marker = f"{MIX_REMINDER_MARKER}:uncategorized"
                title = (
                    "Контентная модель: "
                    f"{count} материалов без категории ({actual}%) — "
                    "классифицируйте материалы в Студии"
                )
            else:
                continue
        else:
            if target < 10 or actual >= target / 2:
                continue
            marker = f"{MIX_REMINDER_MARKER}:{category}"
            title = (
                f"Контентная модель: «{row.get('label_ru')}» ниже цели — "
                f"{actual}% при цели {target}%"
            )
        task = await ensure_owner_task_once(
            session,
            marker=marker,
            title=title,
            note=(f"Создано автоматически по контентной модели канала "
                  f"(D-078). Окно: {mix.get('window_days')} дн., "
                  f"публикаций: {total}."),
            actor_id=actor_id,
            today=today,
        )
        if task is not None:
            created.append(task)
    return created

CLASSIFICATION_MIN_MATCHES = 1


def _normalize(text: str) -> str:
    return text.lower().replace("ё", "е")


def _scan_income_claims(text: str) -> Optional[str]:
    normalized = _normalize(text)
    for pattern in INCOME_CLAIM_PATTERNS:
        if _normalize(pattern) in normalized:
            return pattern
    return None


def _has_attribution(text: str) -> bool:
    normalized = _normalize(text)
    return any(marker in normalized for marker in ATTRIBUTION_MARKERS)


def _cta_suffix_reserve(cta_len: int) -> int:
    """Worst-case length of the appended CTA line ("\n\n{cta}: {url}",
    D-035 Этап C) — used to reserve space inside the Telegram limits so the
    deep link can never be cut off mid-URL."""
    from app.services.links import CODE_LENGTH

    bot_username = get_settings().bot_username
    return 2 + cta_len + 2 + len(f"https://t.me/{bot_username}?start=") + CODE_LENGTH


def classify_content(
    session: AsyncSession, item: ContentItem
) -> tuple[Optional[str], Optional[str]]:
    """Deterministic topic/audience classification + ai_results journal row.

    Returns (topic, audience); both None when nothing matched.
    """
    text = f"{item.title}\n{item.body_text}"
    normalized = _normalize(text)
    best_topic: Optional[str] = None
    best_matches = 0
    for topic, keywords in TOPIC_KEYWORDS.items():
        matches = sum(1 for kw in keywords if _normalize(kw) in normalized)
        if matches > best_matches:
            best_topic, best_matches = topic, matches
    topic = best_topic if best_matches >= CLASSIFICATION_MIN_MATCHES else None
    audience = AUDIENCE_BY_TOPIC.get(topic) if topic else None

    duration_ms = 1  # deterministic scan; kept for the ТЗ §4.12 journal shape
    session.add(
        AiResult(
            task_type="content_classification",
            user_id=None,
            input_text=item.title[:1000],
            output_json=json.dumps(
                {"topic": topic, "audience": audience, "matches": best_matches}
            , ensure_ascii=False)[:500],
            model=CLASSIFIER_MODEL,
            confidence=1.0 if topic else 0.0,
            duration_ms=duration_ms,
        )
    )
    return topic, audience


CAPTION_WINDOW_REFUSAL = (
    "Пост с таким текстом под фото не доставится: под фотографией Telegram "
    "помещается не более 1024 знаков вместе с заголовком, и обязательная "
    "приписка в них не помещается ({size} знаков сейчас). Сократите текст "
    "или уберите фото из материала, затем одобрите публикацию снова."
)
ATTRIBUTION_MISSING_REFUSAL = (
    "Пост не доставится: в тексте нет обязательной приписки независимого "
    "дистрибьютора. Добавьте приписку в конец текста, затем одобрите "
    "публикацию снова."
)
MESSAGE_WINDOW_REFUSAL = (
    "Пост с таким текстом не доставится: текст длиннее лимита Telegram для "
    "сообщения (около 4000 знаков), и обязательная приписка в него не "
    "помещается ({size} знаков сейчас). Сократите текст, затем одобрите "
    "публикацию снова."
)


def _utf16_len(text: str) -> int:
    """Length in UTF-16 code units — Telegram counts its limits this way
    (most emoji cost 2 units)."""
    return len(text.encode("utf-16-le")) // 2


def _delivery_window_problem(
    title: str, text: str, photo: bool, cta_suffix: str = ""
) -> Optional[str]:
    """Reason code of a post that can never be delivered as written, or
    None (D-049). Mirrors the delivery guards character for character: the
    body is cut to the window Telegram shows — the 1024-unit caption under
    a photo or the message window, both less the CTA line — and the
    delivered part must carry the attribution and fit the window in UTF-16
    units (the cut itself is made in characters, so emoji can overshoot)."""
    # As at delivery: the [[MWR]] token in words, `[label](url)` as label.
    expanded, _ = expand_text_links(text.replace(MWR_TOKEN, MWR_MENTION))
    if not _has_attribution(expanded):
        return "attribution missing"
    shown = f"{title}\n\n{expanded}"[:4000]  # the _publication_text cap
    limit = TELEGRAM_CAPTION_LIMIT if photo else TELEGRAM_MESSAGE_LIMIT
    delivered = shown[: max(0, limit - len(cta_suffix))] + cta_suffix
    if not _has_attribution(delivered) or _utf16_len(delivered) > limit:
        return (
            "attribution beyond photo caption limit" if photo
            else "text beyond message window"
        )
    return None


def _delivery_text_problem(
    title: str, text: str, photo: bool, cta_suffix: str = ""
) -> Optional[str]:
    """Why a post with this text can never be delivered — a Russian,
    user-facing explanation, or None (D-049)."""
    code = _delivery_window_problem(title, text, photo, cta_suffix)
    if code is None:
        return None
    if code == "attribution missing":
        return ATTRIBUTION_MISSING_REFUSAL
    template = CAPTION_WINDOW_REFUSAL if photo else MESSAGE_WINDOW_REFUSAL
    shown = f"{title}\n\n{text.replace(MWR_TOKEN, MWR_MENTION)}"[:4000]
    return template.format(size=_utf16_len(shown) + _utf16_len(cta_suffix))


async def pending_delivery_problems(
    session: AsyncSession, publications: list[ContentPublication]
) -> dict[int, str]:
    """D-049: for every PENDING publication among ``publications`` the
    reason code of a text that can never be delivered (None when it is
    deliverable) — the same check the approval will refuse. Computed at
    read time: the photo set and the campaign link can change after the
    publication was requested, so the request-time ``blocked_reason``
    alone goes stale."""
    pending = [p for p in publications if p.status == "pending"]
    if not pending:
        return {}
    item_ids = [p.content_item_id for p in pending]
    translation_ids = [p.translation_id for p in pending if p.translation_id]
    link_ids = [p.cta_share_link_id for p in pending if p.cta_share_link_id]
    items = {
        row.id: row
        for row in (
            await session.execute(
                select(ContentItem).where(ContentItem.id.in_(item_ids))
            )
        ).scalars()
    }
    translations = {
        row.id: row
        for row in (
            await session.execute(
                select(ContentTranslation).where(
                    ContentTranslation.id.in_(translation_ids)
                )
            )
        ).scalars()
    } if translation_ids else {}
    links = {
        row.id: row
        for row in (
            await session.execute(select(ShareLink).where(ShareLink.id.in_(link_ids)))
        ).scalars()
    } if link_ids else {}
    media_languages: dict[int, set] = {}
    for asset_item_id, asset_language in (
        await session.execute(
            select(MediaAsset.content_item_id, MediaAsset.language).where(
                MediaAsset.content_item_id.in_(item_ids),
                MediaAsset.rights_status == "confirmed",
            )
        )
    ).all():
        media_languages.setdefault(asset_item_id, set()).add(asset_language)
    channel_languages = {
        channel.id: channel.language
        for channel in (
            await session.execute(
                select(PublishingChannel).where(
                    PublishingChannel.id.in_(
                        [p.channel_id for p in pending]
                    )
                )
            )
        ).scalars()
    }
    problems: dict[int, str] = {}
    for publication in pending:
        item = items.get(publication.content_item_id)
        source = (
            translations.get(publication.translation_id)
            if publication.translation_id is not None
            else item
        )
        if item is None or source is None:
            continue
        cta_suffix = ""
        link = links.get(publication.cta_share_link_id)
        if publication.cta_text and link is not None and link.is_active:
            cta_suffix = _cta_suffix(publication.cta_text, link.code)
        code = _delivery_window_problem(
            source.title, source.body_text,
            _language_filter(
                channel_languages.get(publication.channel_id)
            ) is not None
            and _media_for(
                media_languages.get(publication.content_item_id, set()),
                channel_languages.get(publication.channel_id),
            ),
            cta_suffix,
        )
        problems[publication.id] = code
    return problems


def _media_for(asset_languages: set, channel_language: Optional[str]) -> bool:
    """D-061: does the material have confirmed media for this channel?"""
    return None in asset_languages or channel_language in asset_languages


def _language_filter(channel_language: Optional[str]):
    """D-061: media made for every channel (no language) plus the media made
    for the publication's channel language."""
    if channel_language is None:
        return MediaAsset.language.is_(None)
    return or_(
        MediaAsset.language.is_(None), MediaAsset.language == channel_language
    )


async def _has_confirmed_photo(
    session: AsyncSession, item: ContentItem, channel_language: Optional[str] = None
) -> bool:
    """A photo OR a video under the post (both use the 1024-unit caption)."""
    confirmed = (
        await session.execute(
            select(MediaAsset.id).where(
                MediaAsset.content_item_id == item.id,
                MediaAsset.rights_status == "confirmed",
                _language_filter(channel_language),
            ).limit(1)
        )
    ).scalar_one_or_none()
    return confirmed is not None


async def _attribution_beyond_caption(
    session: AsyncSession, item: ContentItem, title: str, text: str
) -> bool:
    """Photo posts publish only the first 1024 chars (caption): True when a
    confirmed photo exists and the attribution marker falls outside that
    window — the published post would silently lose it (invariant 2 /
    D-016). Text posts are not capped."""
    if _has_attribution(
        f"{title}\n\n{text.replace(MWR_TOKEN, MWR_TOKEN_RESERVE)}"[
            :TELEGRAM_CAPTION_LIMIT
        ]
    ):
        return False
    confirmed = (
        await session.execute(
            select(MediaAsset.id).where(
                MediaAsset.content_item_id == item.id,
                MediaAsset.rights_status == "confirmed",
            ).limit(1)
        )
    ).scalar_one_or_none()
    return confirmed is not None


async def run_gates(
    session: AsyncSession,
    item: ContentItem,
    text: str,
    source_title: Optional[str] = None,
) -> list[str]:
    """Compliance gate scan; returns the list of blocking reasons (empty =
    eligible for auto publication).

    ``source_title`` is the title that will actually be published —
    translation.title for translated posts (the caption is built from the
    SAME source in ``_publication_text``), item.title otherwise. Scanning
    the published title keeps both the income-claims scan and the caption
    window in sync with what Telegram will show."""
    title = source_title or item.title
    reasons: list[str] = []
    claim = _scan_income_claims(f"{title}\n{text}")
    if claim:
        reasons.append(f"income claims detected ({claim}) — manual_review only")
    if not _has_attribution(text):
        reasons.append("attribution missing — manual_review only")
    elif await _attribution_beyond_caption(session, item, title, text):
        # Hard gate: the caption window would silently drop the attribution.
        reasons.append(
            "attribution beyond photo caption limit — manual_review only"
        )
    unconfirmed = (
        (
            await session.execute(
                select(MediaAsset.id).where(
                    MediaAsset.content_item_id == item.id,
                    MediaAsset.rights_status != "confirmed",
                )
            )
        )
        .scalars()
        .first()
    )
    if unconfirmed is not None:
        reasons.append("media rights not confirmed")
    return reasons


async def ingest_source(
    session: AsyncSession,
    source: ContentSource,
    fetcher: Callable[[str], Awaitable[list[dict[str, Any]]]],
) -> dict[str, int]:
    """Fetch + dedupe items for one RSS source. The fetcher is injectable
    (tests / future Playwright adapter). Returns {created, skipped}."""
    entries = await fetcher(source.url or "")
    created = skipped = 0
    now = datetime.now(timezone.utc)
    for entry in entries:
        url = entry.get("url")
        if not url:
            continue
        exists = (
            await session.execute(
                select(ContentItem.id).where(ContentItem.external_url == url)
            )
        ).scalar_one_or_none()
        if exists is not None:
            skipped += 1
            continue
        session.add(
            ContentItem(
                source_id=source.id,
                external_url=url,
                title=(entry.get("title") or "(no title)")[:500],
                body_text=entry.get("body") or "",
                language=source.language,
                original_published_at=entry.get("published_at"),
                created_at=now,
                updated_at=now,
            )
        )
        created += 1
    await session.commit()
    return {"created": created, "skipped": skipped}


async def default_rss_fetcher(url: str) -> list[dict[str, Any]]:
    """RSS/Atom fetch + parse (stdlib XML; Playwright adapter for HTML
    sources is a later task)."""
    import httpx

    resp = await httpx.AsyncClient(timeout=15, follow_redirects=True).get(url)
    resp.raise_for_status()
    root = ET.fromstring(resp.text)

    def _local(tag: str) -> str:
        return tag.split("}")[-1].lower()

    entries: list[dict[str, Any]] = []
    for element in root.iter():
        if _local(element.tag) != "item":
            continue
        fields: dict[str, str] = {}
        for child in element:
            name = _local(child.tag)
            if name in ("title", "link", "description", "pubdate") and child.text:
                fields[name] = child.text.strip()
        published_at: Optional[datetime] = None
        raw_date = fields.get("pubdate")
        if raw_date:
            try:
                from email.utils import parsedate_to_datetime

                published_at = parsedate_to_datetime(raw_date)
            except (TypeError, ValueError):
                published_at = None
        entries.append(
            {
                "title": fields.get("title", ""),
                "url": fields.get("link", ""),
                "body": fields.get("description", ""),
                "published_at": published_at,
            }
        )
    return entries


async def upsert_translation(
    session: AsyncSession,
    item_id: int,
    language: str,
    title: str,
    body_text: str,
    created_by: int | None,
    tokens_used: int | None = None,
) -> ContentTranslation:
    """Current-state upsert per (item, language)."""
    # Compliance gate (review MVP-012 — TOCTOU): a translation referenced by
    # a pending/approved publication is frozen — editing it after gate
    # approval would bypass income-claims/attribution checks at delivery
    # time (AGENTS.md invariants 4–5).
    active_pub = (
        await session.execute(
            select(ContentPublication.id).where(
                ContentPublication.translation_id == (
                    select(ContentTranslation.id).where(
                        ContentTranslation.content_item_id == item_id,
                        ContentTranslation.language == language,
                    ).scalar_subquery()
                ),
                ContentPublication.status.in_(("pending", "approved")),
            )
        )
    ).scalar_one_or_none()
    if active_pub is not None:
        raise ValueError(
            "translation is referenced by a pending/approved publication — "
            "reject or deliver it before editing"
        )
    row = (
        await session.execute(
            select(ContentTranslation).where(
                ContentTranslation.content_item_id == item_id,
                ContentTranslation.language == language,
            )
        )
    ).scalar_one_or_none()
    if row is None:
        row = ContentTranslation(
            content_item_id=item_id,
            language=language,
            title=title,
            body_text=body_text,
            status="draft",
            created_by=created_by,
        )
        session.add(row)
    else:
        row.title = title
        row.body_text = body_text
        row.status = "draft"
        row.created_by = created_by
    await session.commit()
    await session.refresh(row)
    return row


async def request_publication(
    session: AsyncSession,
    content_item_id: int,
    translation_id: int | None,
    channel_id: int,
    mode: str,
    created_by: int | None,
    cta_text: str | None = None,
) -> ContentPublication:
    """Create a publication attempt and apply the compliance gates.

    auto          -> 'approved' when all gates pass, else 'blocked'
    conditional   -> 'pending' (approval required), blocked on hard gates
    manual_review -> 'pending' always (the review IS the gate)

    With ``cta_text`` (D-035 Этап C) a campaign share link is created and
    its deep link is appended to the delivered message after the body —
    returns are tracked as TouchEvents on that link (D-015)."""

    item = (
        await session.execute(
            select(ContentItem).where(ContentItem.id == content_item_id)
        )
    ).scalar_one_or_none()
    if item is None:
        raise ValueError(f"content item {content_item_id} does not exist")
    if mode not in ("auto", "conditional", "manual_review"):
        raise ValueError(f"unknown publication mode: {mode!r}")
    channel = (
        await session.execute(
            select(PublishingChannel).where(PublishingChannel.id == channel_id)
        )
    ).scalar_one_or_none()
    if channel is None or not channel.is_active:
        raise ValueError(f"channel {channel_id} does not exist or is inactive")
    translation: Optional[ContentTranslation] = None
    if translation_id is not None:
        translation = (
            await session.execute(
                select(ContentTranslation).where(
                    ContentTranslation.id == translation_id
                )
            )
        ).scalar_one_or_none()
        if translation is None or translation.content_item_id != content_item_id:
            raise ValueError("translation does not belong to this content item")

    text = translation.body_text if translation is not None else item.body_text
    source_title = translation.title if translation is not None else item.title
    reasons = await run_gates(session, item, text, source_title)

    cta_text = (cta_text or "").strip() or None
    if cta_text:
        # The CTA line becomes part of the published message, so the
        # income-claims gate MUST scan it too (invariant 4; QA gate D1).
        claim = _scan_income_claims(cta_text)
        if claim:
            reasons.append(
                f"income claims detected in CTA ({claim}) — manual_review only"
            )
        # Photo posts: the CTA line must fit inside the caption window next
        # to the body, or the deep link would be cut off mid-URL (QA D2).
        confirmed_photo = (
            await session.execute(
                select(MediaAsset.id).where(
                    MediaAsset.content_item_id == item.id,
                    MediaAsset.rights_status == "confirmed",
                ).limit(1)
            )
        ).scalar_one_or_none()
        if confirmed_photo is not None and (
            len(f"{source_title}\n\n{text}") + _cta_suffix_reserve(len(cta_text))
            > TELEGRAM_CAPTION_LIMIT
        ):
            reasons.append("cta beyond photo caption limit — shorten the text")

    hard_block = any(
        "income claims" in reason
        or "attribution" in reason
        or "cta beyond" in reason
        for reason in reasons
    )
    soft_block = any("media rights" in reason for reason in reasons)

    if mode == "manual_review":
        # Manual Review IS the gate (ТЗ §4.11): income claims / unknown
        # rights / disputed material are allowed here pending approval.
        status = "pending"
        blocked_reason = "; ".join(reasons) or None
    elif hard_block or (mode == "auto" and soft_block):
        status = "blocked"
        blocked_reason = "; ".join(reasons) or "compliance gate failed"
    elif mode == "auto":
        status = "approved"
        blocked_reason = None
    else:
        # conditional: eligible pending approval
        status = "pending"
        blocked_reason = "; ".join(reasons) or None

    if any("cta beyond" in reason for reason in reasons):
        # Hard technical/compliance limit in EVERY mode (incl. manual_review):
        # a photo post with a CTA whose body leaves no room for the link
        # inside the 1024-char caption window would deliver with either the
        # attribution marker or the deep link cut off (invariant 2). A
        # Telegram limit cannot be approved by a human — only shorter text
        # fixes it (D-035 Этап C, QA gate D2).
        status = "blocked"
        blocked_reason = "; ".join(reasons)

    cta_share_link_id: int | None = None
    if cta_text and status != "blocked":
        # Этап C (D-035): the CTA deep link IS a campaign share link —
        # touches/leads via it are attributed per D-015 (system → Central).
        # A blocked publication is terminal and never delivers, so no link
        # is created for it (no orphaned active campaign link).
        from app.services.links import generate_share_link_code

        link = ShareLink(
            code=generate_share_link_code(),
            source="publication",
            campaign=f"content-{content_item_id}",
            language=channel.language,
            referrer_type="system",
            is_active=True,
            created_by=created_by,
        )
        session.add(link)
        await session.flush()
        cta_share_link_id = link.id

    publication = ContentPublication(
        content_item_id=content_item_id,
        translation_id=translation_id,
        channel_id=channel_id,
        mode=mode,
        status=status,
        blocked_reason=blocked_reason,
        created_by=created_by,
        cta_text=cta_text,
        cta_share_link_id=cta_share_link_id,
        # D-048: an auto-approved row snapshots its text right away; a
        # pending row gets its snapshot at the human approval.
        approved_text_hash=(
            approved_text_hash(source_title, text, cta_text)
            if status == "approved"
            else None
        ),
    )
    session.add(publication)
    await session.commit()
    await session.refresh(publication)
    return publication


def approved_text_hash(
    source_title: str, body_text: str, cta_text: Optional[str]
) -> str:
    """SHA-256 of everything an approval covers (D-048): the published
    title, body and CTA line."""
    payload = f"{source_title}\n\n{body_text}"
    if cta_text:
        payload += f"\n\n{cta_text}"
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


async def _approved_source(
    session: AsyncSession, publication: ContentPublication
) -> tuple[ContentItem, Optional[ContentTranslation]]:
    """The item and the translation (None for item-language publications)
    whose text this publication delivers."""
    item = await session.get(ContentItem, publication.content_item_id)
    if item is None:  # FK is RESTRICT — defensive only
        raise ValueError("publication material no longer exists")
    translation = (
        await session.get(ContentTranslation, publication.translation_id)
        if publication.translation_id is not None
        else None
    )
    return item, translation


def _snapshot_hash(
    item: ContentItem,
    translation: Optional[ContentTranslation],
    publication: ContentPublication,
) -> str:
    source = translation if translation is not None else item
    return approved_text_hash(source.title, source.body_text, publication.cta_text)


async def _publication_cta_suffix(
    session: AsyncSession, publication: ContentPublication
) -> str:
    """The campaign line the delivery appends to this publication
    ("" when the publication has no active campaign link)."""
    if not publication.cta_text or publication.cta_share_link_id is None:
        return ""
    link = await session.get(ShareLink, publication.cta_share_link_id)
    if link is None or not link.is_active:
        return ""
    return _cta_suffix(publication.cta_text, link.code)


async def _refuse_if_undeliverable(
    session: AsyncSession,
    publication: ContentPublication,
    item: ContentItem,
    translation: Optional[ContentTranslation],
) -> None:
    """D-049: raise ValueError with a Russian explanation when the post can
    never be delivered (attribution missing or outside the window)."""
    source = translation if translation is not None else item
    channel = await session.get(PublishingChannel, publication.channel_id)
    problem = _delivery_text_problem(
        source.title,
        source.body_text,
        await _has_confirmed_photo(
            session, item, channel.language if channel is not None else None
        ),
        await _publication_cta_suffix(session, publication),
    )
    if problem is not None:
        raise ValueError(problem)


async def approve_publications_together(
    session: AsyncSession, publication_ids: list[int], actor_id: int | None = None
) -> Optional[list[ContentPublication]]:
    """D-060: one human click approves several pending publications (the
    Russian post and its English sibling) — all of them or none. Each text
    must be deliverable (D-049) and gets its approved-text snapshot
    (D-048). None when any of the rows is missing or not pending."""
    ids = sorted(set(publication_ids))
    rows = (
        await session.execute(
            select(ContentPublication)
            .where(ContentPublication.id.in_(ids))
            .with_for_update()
        )
    ).scalars().all()
    if len(rows) != len(ids) or any(row.status != "pending" for row in rows):
        return None
    for publication in rows:  # checks first: a refusal changes nothing
        item, translation = await _approved_source(session, publication)
        await _refuse_if_undeliverable(session, publication, item, translation)
    now = datetime.now(timezone.utc)
    for publication in rows:
        publication.status = "approved"
        item, translation = await _approved_source(session, publication)
        publication.approved_text_hash = _snapshot_hash(
            item, translation, publication
        )
        if actor_id is not None:
            publication.updated_at = now
    await session.commit()
    for publication in rows:
        await session.refresh(publication)
    return rows


async def set_publication_status(
    session: AsyncSession,
    publication_id: int,
    status: str,
    actor_id: int | None = None,
) -> Optional[ContentPublication]:
    """Approve/reject a pending publication (content:publish)."""
    publication = (
        await session.execute(
            select(ContentPublication).where(
                ContentPublication.id == publication_id
            )
        )
    ).scalar_one_or_none()
    if publication is None or publication.status != "pending":
        return None
    if status not in ("approved", "rejected"):
        raise ValueError(f"invalid publication status transition: {status!r}")
    publication.status = status
    if status == "approved":
        # Snapshot the approved text (D-048): re-queue and delivery refuse
        # any text edited after this approval.
        item, translation = await _approved_source(session, publication)
        source = translation if translation is not None else item
        # D-049 (owner request 07.12.2026): say it at approval time — a post
        # whose text can never be delivered (attribution missing or outside
        # the window Telegram shows) could only end in a failed delivery.
        # Nothing is kept: the row stays pending. Read what the message
        # needs before the rollback — it expires the loaded objects.
        try:
            await _refuse_if_undeliverable(session, publication, item, translation)
        except ValueError:
            await session.rollback()
            raise
        publication.approved_text_hash = _snapshot_hash(
            item, translation, publication
        )
    if actor_id is not None:
        publication.updated_at = datetime.now(timezone.utc)
    if status == "rejected" and publication.cta_share_link_id is not None:
        # Soft-deactivate the campaign link: a rejected publication never
        # delivers, so its CTA deep link must stop creating touch events
        # (ShareLink deactivation semantics, D-015).
        link = (
            await session.execute(
                select(ShareLink).where(
                    ShareLink.id == publication.cta_share_link_id
                )
            )
        ).scalar_one_or_none()
        if link is not None:
            link.is_active = False
    await session.commit()
    await session.refresh(publication)
    return publication


MWR_TOKEN = "[[MWR]]"  # author-typed placeholder for the ref link (D-044)
MWR_MENTION = "MWR Life"  # the clickable attribution mention
# Worst-case expansion reserve for length checks: the url field is capped
# at 500 chars ("https://" + host/path).
MWR_TOKEN_RESERVE = "https://" + "x" * 492


def apply_mwr_token(text: str, mwr_ref_url: Optional[str]) -> str:
    """Expand the [[MWR]] token into the WORDS «MWR Life» — the referral
    link is hidden behind them at delivery time (text_link entities, see
    mwr_entities); without a URL the words stay plain so no raw token ever
    reaches Telegram."""
    if MWR_TOKEN not in text:
        return text
    return text.replace(MWR_TOKEN, MWR_MENTION)


def _cta_suffix(cta_text: str, code: str) -> str:
    """The campaign line appended to the body at delivery (D-035 Этап C):
    "\n\n{cta}: {deep link}" — never cut off by the Telegram limits."""
    return (
        "\n\n"
        + f"{cta_text}: "
        + f"https://t.me/{get_settings().bot_username}?start={code}"
    )


def mwr_entities(text: str) -> list[tuple[int, int]]:
    """(offset, length) of EVERY «MWR Life» occurrence in UTF-16 code
    units (Telegram entity offsets) — the token-expanded mentions and the
    attribution tail all carry the hidden referral link. Empty when the
    mention is absent (e.g. cut by the caption window)."""
    # Case-sensitive on purpose: the gate is case-insensitive, so a
    # degraded-case mention passes compliance but simply gets no link.
    result: list[tuple[int, int]] = []
    idx = text.find(MWR_MENTION)
    while idx != -1:
        offset = len(text[:idx].encode("utf-16-le")) // 2
        length = len(MWR_MENTION.encode("utf-16-le")) // 2
        result.append((offset, length))
        idx = text.find(MWR_MENTION, idx + len(MWR_MENTION))
    return result


_TEXT_LINK_MARKUP = re.compile(r"\[([^\[\]\n]+)\]\((https?://[^\s()]+)\)")


def expand_text_links(text: str) -> tuple[str, list[tuple[int, int, str]]]:
    """D-059: `[label](url)` becomes the label alone, with the URL hidden
    behind it — exactly what a Telegram text_link does. Returns the plain
    text and the link spans as (offset, length, url) in UTF-16 code units
    (Telegram entity offsets)."""
    plain: list[str] = []
    spans: list[tuple[int, int, str]] = []
    position = 0
    units = 0
    for match in _TEXT_LINK_MARKUP.finditer(text):
        chunk = text[position : match.start()]
        plain.append(chunk)
        units += _utf16_len(chunk)
        label, url = match.group(1), match.group(2)
        spans.append((units, _utf16_len(label), url))
        plain.append(label)
        units += _utf16_len(label)
        position = match.end()
    plain.append(text[position:])
    return "".join(plain), spans


def _link_entities(
    text: str,
    spans: list[tuple[int, int, str]],
    cta_suffix: str = "",
) -> list["object"]:
    """Telegram text_link entities for the spans that lie inside the BODY
    of ``text`` (a label cut by a caption/message limit is dropped whole —
    with a CTA line appended, a label must not run into that line and a
    cut-away label must not land on it)."""
    from aiogram.types import MessageEntity

    body = (
        text[: len(text) - len(cta_suffix)]
        if cta_suffix and text.endswith(cta_suffix)
        else text
    )
    limit = _utf16_len(body)
    return [
        MessageEntity(type="text_link", offset=offset, length=length, url=url)
        for offset, length, url in spans
        if offset + length <= limit
    ]


def _publication_text_with_links(
    publication: ContentPublication,
    item: ContentItem,
    translation: Optional[ContentTranslation],
    mwr_ref_url: Optional[str] = None,
) -> tuple[str, list[tuple[int, int, str]]]:
    """The delivered text (token expanded, link markup removed, capped at
    4000 chars) and the spans of its `[label](url)` links."""
    source = translation if translation is not None else item
    raw = apply_mwr_token(f"{source.title}\n\n{source.body_text}", mwr_ref_url)
    text, spans = expand_text_links(raw)
    return text[:4000], spans


def _publication_text(
    publication: ContentPublication,
    item: ContentItem,
    translation: Optional[ContentTranslation],
    mwr_ref_url: Optional[str] = None,
) -> str:
    # Expand BEFORE truncating: a token straddling the cap must never leak
    # a raw fragment, and the attribution tail must not be pushed out by
    # the expansion (the delivery fail-safe below still guards it).
    return _publication_text_with_links(
        publication, item, translation, mwr_ref_url
    )[0]


async def process_pending_publications(
    bot: Any,
    session_factory: Callable[[], AsyncSession],
    publication_id: int | None = None,
) -> dict[str, int]:
    """Deliver approved publications to their Telegram channels (bot loop).

    ``with_for_update(skip_locked=True)`` — safe for N bot instances on
    PostgreSQL; row updates are operational delivery state (the attempt
    row itself stays in the audit trail).
    """
    delivered = failed = 0
    async with session_factory() as db:
        rows = (
            await db.execute(
                select(ContentPublication, PublishingChannel, ContentItem)
                .join(
                    PublishingChannel,
                    PublishingChannel.id == ContentPublication.channel_id,
                )
                .join(ContentItem, ContentItem.id == ContentPublication.content_item_id)
                .outerjoin(
                    ContentTranslation,
                    ContentTranslation.id == ContentPublication.translation_id,
                )
                .where(
                    ContentPublication.status == "approved",
                    PublishingChannel.is_active.is_(True),
                    PublishingChannel.kind == "telegram",
                    *(
                        [ContentPublication.id == publication_id]
                        if publication_id is not None
                        else []
                    ),
                )
                .with_for_update(of=ContentPublication, skip_locked=True)
            )
        ).all()
        now_utc = datetime.now(timezone.utc).time()
        for publication, channel, item in rows:
            # Daily delivery window (MVP-016, UTC): outside the window the
            # approved publication simply waits — no state change, it
            # delivers when the window opens. NULL/NULL = round-the-clock.
            if channel.publish_from is not None and channel.publish_to is not None:
                if not (channel.publish_from <= now_utc < channel.publish_to):
                    continue
            translation = (
                await db.execute(
                    select(ContentTranslation).where(
                        ContentTranslation.id == publication.translation_id
                    )
                )
            ).scalar_one_or_none() if publication.translation_id is not None else None
            # D-048: the approval covered ONE text. Under the row lock,
            # right before sending — an edit that landed between the
            # approval (or re-queue) and this delivery must not go out.
            if publication.approved_text_hash is not None and (
                _snapshot_hash(item, translation, publication)
                != publication.approved_text_hash
            ):
                publication.status = "blocked"
                publication.blocked_reason = TEXT_CHANGED_REASON
                if publication.cta_share_link_id is not None:
                    # A blocked publication never delivers, so its campaign
                    # link must stop creating touch events — unless the same
                    # link is already live in the channel (a resend clone
                    # shares it with the delivered original).
                    live = (
                        await db.execute(
                            select(ContentPublication.id).where(
                                ContentPublication.cta_share_link_id
                                == publication.cta_share_link_id,
                                ContentPublication.status == "published",
                                ContentPublication.id != publication.id,
                            ).limit(1)
                        )
                    ).scalar_one_or_none()
                    if live is None:
                        link = await db.get(ShareLink, publication.cta_share_link_id)
                        if link is not None:
                            link.is_active = False
                await db.commit()
                continue
            # CTA deep link (D-035 Этап C): the campaign line is appended
            # AFTER the body, so the attribution position inside the caption
            # window is unchanged (the gate checked it at request time).
            cta_suffix = ""
            if publication.cta_text and publication.cta_share_link_id is not None:
                cta_link = (
                    await db.execute(
                        select(ShareLink).where(
                            ShareLink.id == publication.cta_share_link_id
                        )
                    )
                ).scalar_one_or_none()
                if cta_link is not None and cta_link.is_active:
                    cta_suffix = _cta_suffix(
                        publication.cta_text, cta_link.code
                    )

            # D-044: the creator's personal MWR Life referral URL — the
            # [[MWR]] token expands to it and the attribution «MWR Life»
            # mention becomes a clickable link. Referral credit follows the
            # author; without a personal URL everything stays plain text.
            mwr_ref_url = None
            if publication.created_by is not None:
                mwr_ref_url = await db.scalar(
                    select(User.mwr_ref_url).where(
                        User.id == publication.created_by
                    )
                )
            base_text, link_spans = _publication_text_with_links(
                publication, item, translation, mwr_ref_url
            )
            text = base_text

            def _with_cta(limit: int) -> str:
                """Body truncated to leave room for the CTA line, then the
                CTA appended — the deep link is never cut off by the
                Telegram caption/message limits."""
                if not cta_suffix:
                    return base_text[:limit]
                return (
                    base_text[: max(0, limit - len(cta_suffix))] + cta_suffix
                )

            text = _with_cta(TELEGRAM_MESSAGE_LIMIT)
            # Photo delivery (MVP-014): confirmed assets, NEWEST first
            # (highest id = most recent upload — re-uploading a fixed photo
            # replaces a broken one — the material is deleted and created
            # anew, D-050). 1 photo → send_photo,
            # 2–10 → one send_media_group (caption on the first item), >10
            # is not reachable through the upload cap (defensive limit here).
            # ALL files are resolved and checked BEFORE the Telegram call:
            # a missing file fails the whole publication (no partial sends).
            media = (
                (
                    await db.execute(
                        select(MediaAsset)
                        .where(
                            MediaAsset.content_item_id == item.id,
                            MediaAsset.rights_status == "confirmed",
                            _language_filter(channel.language),
                        )
                        .order_by(MediaAsset.id.desc())
                        .limit(MAX_PHOTOS_PER_POST)
                    )
                )
                .scalars()
                .all()
            )
            # D-061: a post carries photos OR a video; when both were
            # uploaded the video is the post and the photos stay unused.
            videos = [asset for asset in media if asset.kind == "video"]
            photos = [asset for asset in media if asset.kind != "video"]
            try:
                caption_entity = None
                if media:
                    # Fail-safe (invariant 2): the photo caption is only the
                    # first 1024 chars — if the attribution marker falls
                    # outside it (e.g. a publication approved before the
                    # photo/body configuration changed), the post must NOT
                    # go out silently without the attribution.
                    caption = _with_cta(TELEGRAM_CAPTION_LIMIT)
                    if not _has_attribution(caption):
                        raise ValueError(
                            "caption window would drop the attribution marker"
                            " — shorten the text"
                        )
                    if mwr_ref_url:
                        spans = mwr_entities(caption)
                        if spans:
                            from aiogram.types import MessageEntity

                            caption_entity = [
                                MessageEntity(
                                    type="text_link",
                                    offset=off,
                                    length=length,
                                    url=mwr_ref_url,
                                )
                                for off, length in spans
                            ]
                    # D-059: `[label](url)` links hidden behind their label.
                    hidden = _link_entities(caption, link_spans, cta_suffix)
                    if hidden:
                        caption_entity = hidden + (caption_entity or [])
                if not media:
                    # Symmetric fail-safe (invariant 2): the message path
                    # truncates at 4096 — if the [[MWR]] expansion pushed the
                    # attribution mention out, the post must NOT go out.
                    if not _has_attribution(text):
                        raise ValueError(
                            "message window would drop the attribution marker"
                            " — shorten the text"
                        )
                    entities = None
                    if mwr_ref_url:
                        spans = mwr_entities(text)
                        if spans:
                            from aiogram.types import MessageEntity

                            entities = [
                                MessageEntity(
                                    type="text_link",
                                    offset=off,
                                    length=length,
                                    url=mwr_ref_url,
                                )
                                for off, length in spans
                            ]
                    hidden = _link_entities(text, link_spans, cta_suffix)  # D-059
                    if hidden:
                        entities = hidden + (entities or [])
                    message = await bot.send_message(
                        chat_id=channel.chat_id, text=text, entities=entities
                    )
                elif videos:
                    from aiogram.types import FSInputFile

                    file_path = resolve_media_path(videos[0].file_key)
                    if not file_path.is_file():
                        raise FileNotFoundError(videos[0].file_key)
                    message = await bot.send_video(
                        chat_id=channel.chat_id,
                        video=FSInputFile(file_path),
                        caption=caption,
                        caption_entities=caption_entity or None,
                    )
                elif len(photos) == 1:
                    file_path = resolve_media_path(photos[0].file_key)
                    if not file_path.is_file():
                        raise FileNotFoundError(photos[0].file_key)
                    # Lazy import: the service stays duck-typed (bot: Any);
                    # aiogram is only required in the bot runtime, and the
                    # tests exercise this branch with a fake bot.
                    from aiogram.types import FSInputFile

                    message = await bot.send_photo(
                        chat_id=channel.chat_id,
                        photo=FSInputFile(file_path),
                        caption=caption,
                        caption_entities=caption_entity or None,
                    )
                else:
                    paths = []
                    for asset in photos:
                        file_path = resolve_media_path(asset.file_key)
                        if not file_path.is_file():
                            raise FileNotFoundError(asset.file_key)
                        paths.append(file_path)
                    from aiogram.types import FSInputFile, InputMediaPhoto

                    media = [
                        InputMediaPhoto(
                            media=FSInputFile(path),
                            caption=(caption if i == 0 else None),
                            caption_entities=(
                                caption_entity if i == 0 else None
                            ),
                        )
                        for i, path in enumerate(paths)
                    ]
                    # Telegram shows the group's first caption — the gated
                    # attribution window lives there (TELEGRAM_CAPTION_LIMIT).
                    message = (
                        await bot.send_media_group(
                            chat_id=channel.chat_id, media=media
                        )
                    )[0]
                publication.status = "published"
                publication.published_message_id = str(message.message_id)
                publication.published_at = datetime.now(timezone.utc)
                await db.commit()
                delivered += 1
            except Exception as exc:  # Telegram/network/storage error → failed (the post is deleted and
                # created anew, D-050)
                publication.status = "failed"
                publication.blocked_reason = str(exc)[:255]
                await db.commit()
                failed += 1
    return {"delivered": delivered, "failed": failed}


TEXT_CHANGED_REASON = "text changed after approval — create a new publication"


async def _assert_requeue_allowed(
    session: AsyncSession, publication: ContentPublication
) -> str:
    """Refuse (ValueError → HTTP 422) a re-queue (resend) when the
    text is no longer the one that was approved (D-048). Returns the
    snapshot hash of the text that IS re-queued.

    With a snapshot the CURRENT title/body/CTA must hash to
    ``approved_text_hash``: unchanged text keeps its approval whatever the
    gates would say today (Manual Review IS the gate for income claims);
    any edit after approval — compliant or not — means a new publication
    is needed. Rows approved before the snapshot existed (NULL) fall back
    to the hard gates (income claims, attribution) on the CURRENT text
    (D-047) — the item/translation are only frozen while a publication is
    pending/approved — and gain their snapshot from this re-queue on."""
    item, translation = await _approved_source(session, publication)
    current = _snapshot_hash(item, translation, publication)
    if publication.approved_text_hash is not None:
        if current != publication.approved_text_hash:
            raise ValueError(TEXT_CHANGED_REASON)
        return current
    text = (
        translation.body_text
        if translation is not None
        else item.body_text
    )
    source_title = (
        translation.title if translation is not None else item.title
    )
    reasons = await run_gates(session, item, text, source_title)
    hard = [
        r for r in reasons
        if "income claims" in r or "attribution" in r
    ]
    if hard:
        raise ValueError(
            "the current text no longer passes compliance gates ("
            + "; ".join(hard)
            + ") — edit the material or create a new publication"
        )
    return current


async def resend_publication(
    session: AsyncSession, publication_id: int, actor_id: Optional[int]
) -> Optional[ContentPublication]:
    """Resend an already DELIVERED post to its channel without changes
    (D-045, owner request 07.12.2026): a NEW append-only publication row
    is created (mode preserved, status approved) carrying the same item,
    translation, channel, CTA link and approved-text snapshot. The CURRENT
    text must still match that snapshot (D-048): text edited after the
    approval — compliant or not — raises ValueError (HTTP 422), so a
    resend only ever delivers what was approved. The original row stays
    `published` for the audit trail. Delivery-time guards (channel
    window, attribution fail-safes, MWR link) apply as usual."""
    publication = await session.get(ContentPublication, publication_id)
    if publication is None:
        return None
    if publication.status != "published":
        raise ValueError(
            "only delivered (published) posts can be resent — "
            "failed ones are deleted and created anew"
        )
    channel = await session.get(PublishingChannel, publication.channel_id)
    if channel is None or not channel.is_active:
        raise ValueError("channel does not exist or is inactive")
    # The item/translation are mutable after delivery — a resend must
    # never carry text that differs from the approved one.
    snapshot = await _assert_requeue_allowed(session, publication)
    clone = ContentPublication(
        content_item_id=publication.content_item_id,
        translation_id=publication.translation_id,
        channel_id=publication.channel_id,
        mode=publication.mode,
        status="approved",
        created_by=actor_id,
        cta_text=publication.cta_text,
        cta_share_link_id=publication.cta_share_link_id,
        approved_text_hash=snapshot,
    )
    session.add(clone)
    await session.commit()
    await session.refresh(clone)
    return clone


async def delete_content_item_everywhere(
    session: AsyncSession, item_id: int
) -> Optional[list[int]]:
    """D-050: erase a material with everything the system keeps about it —
    its publications in every status (approved and published included),
    translations, media rows and stored files, and the campaign links the
    publications were created with. Returns the ids of the deleted
    publications, or None when there is no such material.

    Kept on purpose (owner decision 07.12.2026): the messages already
    delivered to the Telegram channels; touch events and campaign
    expenses — they describe leads and money, not the post — so a campaign
    link that still has either is deactivated, not deleted.

    The material row is locked first: the delivery loop takes the same
    lock through its publications, and a publication requested for the
    material at the same moment waits for this transaction and then
    fails its foreign key — the material is gone. The database goes
    before the files: only once every row is erased are the stored files
    removed, so a failed delete never leaves rows pointing at missing
    files."""
    item = (
        await session.execute(
            select(ContentItem).where(ContentItem.id == item_id).with_for_update()
        )
    ).scalar_one_or_none()
    if item is None:
        return None
    # Publications are erased BEFORE their links are touched: the delivery
    # loop locks in the same order (publication, then link).
    link_ids = {
        link_id
        for (link_id,) in (
            await session.execute(
                select(ContentPublication.cta_share_link_id).where(
                    ContentPublication.content_item_id == item_id,
                    ContentPublication.cta_share_link_id.is_not(None),
                )
            )
        ).all()
    }
    # Bulk deletes by material, not by the rows read above: a publication
    # requested for the material a moment ago goes with the rest.
    publication_ids = [
        pub_id
        for (pub_id,) in (
            await session.execute(
                select(ContentPublication.id).where(
                    ContentPublication.content_item_id == item_id
                )
            )
        ).all()
    ]
    await session.execute(
        delete(ContentPublication).where(
            ContentPublication.content_item_id == item_id
        )
    )
    for link_id in link_ids:
        link = await session.get(ShareLink, link_id)
        if link is None:
            continue
        touches = (
            await session.scalar(
                select(func.count())
                .select_from(TouchEvent)
                .where(TouchEvent.share_link_id == link_id)
            )
        ) or 0
        expenses = (
            await session.scalar(
                select(func.count())
                .select_from(CampaignExpense)
                .where(CampaignExpense.share_link_id == link_id)
            )
        ) or 0
        if touches or expenses:
            link.is_active = False
        else:
            await session.delete(link)

    await session.execute(
        delete(ContentTranslation).where(
            ContentTranslation.content_item_id == item_id
        )
    )
    file_keys = [
        file_key
        for (file_key,) in (
            await session.execute(
                select(MediaAsset.file_key).where(
                    MediaAsset.content_item_id == item_id
                )
            )
        ).all()
    ]
    await session.execute(
        delete(MediaAsset).where(MediaAsset.content_item_id == item_id)
    )
    await session.delete(item)
    try:
        await session.commit()
    except IntegrityError:
        # An expense recorded on a campaign link a moment ago (invisible
        # to this transaction) keeps that link: start over — the second
        # pass sees the expense and deactivates the link instead.
        await session.rollback()
        return await delete_content_item_everywhere(session, item_id)

    from app.services.media_storage import resolve_media_path

    for file_key in file_keys:
        try:
            os.remove(resolve_media_path(file_key))
        except Exception:  # noqa: BLE001 — the rows are gone; a file left behind harms nothing
            pass
    return publication_ids


async def process_scheduled_ingestion(
    session_factory: Callable[[], AsyncSession],
    fetcher: Callable[[str], Awaitable[list[dict[str, Any]]]] = default_rss_fetcher,
) -> dict[str, Any]:
    """Run ingestion for ALL active rss sources (scheduler/bot loop).

    Per-source errors are tolerated and reported — one broken feed must not
    stop the others (CONTENT_SOURCES.md §3)."""
    async with session_factory() as db:
        sources = (
            await db.execute(
                select(ContentSource).where(
                    ContentSource.is_active.is_(True),
                    ContentSource.kind == "rss",
                )
            )
        ).scalars().all()
    results: list[dict[str, Any]] = []
    created_total = skipped_total = 0
    for source in sources:
        async with session_factory() as db:
            try:
                outcome = await ingest_source(db, source, fetcher)
                created_total += outcome["created"]
                skipped_total += outcome["skipped"]
                results.append({"source": source.code, **outcome})
            except Exception as exc:  # noqa: BLE001 — per-source tolerance
                results.append({"source": source.code, "error": str(exc)[:200]})
    return {
        "sources_processed": len(sources),
        "created": created_total,
        "skipped": skipped_total,
        "results": results,
    }
_FACT_PATTERN = re.compile(r"\d+(?:[.,]\d+)?")


def _facts(text: str) -> set[str]:
    """Normalized numeric facts: numbers/dates/prices must survive
    translation 1:1."""
    return {m.replace(",", "").replace(" ", "") for m in _FACT_PATTERN.findall(text)}


async def ai_draft_translation(
    session: AsyncSession,
    adapter: Any,
    item: ContentItem,
    target_language: str,
    actor_id: int | None = None,
) -> ContentTranslation:
    """AI draft of a publication translation (MVP-017 stage 2, D-008).

    The LLM translates title and body; a deterministic fact check rejects
    drafts that lose numeric facts from the source (ТЗ §7.2-12). The
    result is saved as a DRAFT — a human reviews it and moves it to ready;
    it is never published as-is. Journalled into ai_results."""
    if target_language == item.language:
        raise ValueError("target language equals the source language")
    title_res = await adapter.translate(item.title, item.language, target_language)
    body_res = await adapter.translate(item.body_text, item.language, target_language)
    lost = _facts(f"{item.title} {item.body_text}") - _facts(
        f"{title_res['translation']} {body_res['translation']}"
    )
    if lost:
        raise ValueError(
            "AI-перевод изменил фактические условия (ТЗ §7.2-12); "
            f"потеряны значения: {sorted(lost)}"
        )
    tokens = (title_res.get("tokens") or 0) + (body_res.get("tokens") or 0)
    translation = await upsert_translation(
        session,
        item.id,
        target_language,
        title_res["translation"],
        body_res["translation"],
        actor_id,
        tokens_used=tokens or None,
    )
    session.add(
        AiResult(
            task_type="translation",
            user_id=actor_id,
            input_text=f"{item.title} {item.body_text}"[:1000],
            output_json=json.dumps(
                {
                    "language": target_language,
                    "tokens": (title_res.get("tokens") or 0)
                    + (body_res.get("tokens") or 0),
                    "title": title_res["translation"][:120],
                }
            , ensure_ascii=False)[:500],
            model=body_res["model"],
            confidence=0.0,
            duration_ms=title_res["duration_ms"] + body_res["duration_ms"],
        )
    )
    await session.commit()
    await session.refresh(translation)
    return translation


async def auto_draft_second_language(
    session: AsyncSession,
    adapter: Any,
    publication: ContentPublication,
    item: ContentItem,
    actor_id: int | None = None,
) -> str:
    """MVP-017 stage 3 (variant B, ТЗ multilingual adaptation): on approval
    of a publication the SECOND language of the ru/en pair is auto-drafted.

    Insert-if-missing: if any translation for the pair language already
    exists (draft or ready) — nothing is generated (a human may be editing
    it). Numeric facts must survive 1:1 (§7.2-12); failures raise (the
    approve route journals them and never blocks the approval)."""
    target = "en" if item.language == "ru" else "ru"
    existing = (
        await session.execute(
            select(ContentTranslation).where(
                ContentTranslation.content_item_id == item.id,
                ContentTranslation.language == target,
            )
        )
    ).scalar_one_or_none()
    if existing is not None:
        return f"skipped: {target} translation already exists"
    title_res = await adapter.translate(item.title, item.language, target)
    body_res = await adapter.translate(item.body_text, item.language, target)
    lost = _facts(f"{item.title} {item.body_text}") - _facts(
        f"{title_res['translation']} {body_res['translation']}"
    )
    if lost:
        raise ValueError(
            "AI-перевод изменил фактические условия (ТЗ §7.2-12); "
            f"потеряны значения: {sorted(lost)}"
        )
    translation = await upsert_translation(
        session,
        item.id,
        target,
        title_res["translation"],
        body_res["translation"],
        actor_id,
    )
    session.add(
        AiResult(
            task_type="translation",
            user_id=actor_id,
            input_text=f"{item.title} {item.body_text}"[:1000],
            output_json=json.dumps(
                {
                    "trigger": "auto-on-approval",
                    "language": target,
                    "tokens": (title_res.get("tokens") or 0)
                    + (body_res.get("tokens") or 0),
                    "title": title_res["translation"][:120],
                }
            , ensure_ascii=False)[:500],
            model=body_res["model"],
            confidence=0.0,
            duration_ms=title_res["duration_ms"] + body_res["duration_ms"],
        )
    )
    await session.commit()
    return f"created: {target} draft (translation id {translation.id})"


async def deliver_publication_now(
    publication_id: int,
    session_factory: Callable[[], AsyncSession],
    bot_token: str,
) -> dict[str, int]:
    """Immediate delivery of ONE approved publication (owner request):
    builds an ad-hoc Telegram bot and runs the delivery loop scoped to a
    single row. Requires BOT_TOKEN; raises RuntimeError without it."""
    if not bot_token:
        raise RuntimeError(
            "BOT_TOKEN не настроен — немедленная доставка недоступна "
            "(публикация останется в очереди approved для bot-поллера)"
        )
    from aiogram import Bot

    bot = Bot(token=bot_token)
    try:
        return await process_pending_publications(
            bot, session_factory, publication_id=publication_id
        )
    finally:
        await bot.session.close()
