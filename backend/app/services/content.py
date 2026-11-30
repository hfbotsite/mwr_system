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

import json
import re
import xml.etree.ElementTree as ET
from datetime import datetime, timezone
from typing import Any, Awaitable, Callable, Optional

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.audience import AiResult
from app.models.content import (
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
# 'определение темы, аудитории и типа публикации').
TOPIC_KEYWORDS: dict[str, list[str]] = {
    "travel": ["путешеств", "отел", "тур", "перелет", "курорт", "направлен", "travel", "hotel", "flight", "resort", "destination"],
    "membership": ["членств", "клуб", "подписк", "скидк", "membership", "club", "subscription", "discount"],
    "business": ["бизнес", "партнер", "команд", "доход", "заработ", "business", "partner", "team", "income"],
}

AUDIENCE_BY_TOPIC = {
    "travel": "customer",
    "membership": "customer",
    "business": "partner",
}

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
    elif not _has_attribution(f"{title}\n\n{text}"[:TELEGRAM_CAPTION_LIMIT]):
        # Photo posts publish only the first 1024 chars (caption): if the
        # attribution marker falls beyond the caption window, the published
        # post would silently lose it (invariant 2 / D-016) → hard gate.
        # Only when a confirmed photo exists — text posts are not capped.
        confirmed = (
            await session.execute(
                select(MediaAsset.id).where(
                    MediaAsset.content_item_id == item.id,
                    MediaAsset.rights_status == "confirmed",
                ).limit(1)
            )
        ).scalar_one_or_none()
        if confirmed is not None:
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
) -> ContentPublication:
    """Create a publication attempt and apply the compliance gates.

    auto          -> 'approved' when all gates pass, else 'blocked'
    conditional   -> 'pending' (approval required), blocked on hard gates
    manual_review -> 'pending' always (the review IS the gate)
    """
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

    hard_block = any(
        "income claims" in reason or "attribution" in reason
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

    publication = ContentPublication(
        content_item_id=content_item_id,
        translation_id=translation_id,
        channel_id=channel_id,
        mode=mode,
        status=status,
        blocked_reason=blocked_reason,
        created_by=created_by,
    )
    session.add(publication)
    await session.commit()
    await session.refresh(publication)
    return publication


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
    if actor_id is not None:
        publication.updated_at = datetime.now(timezone.utc)
    await session.commit()
    await session.refresh(publication)
    return publication


def _publication_text(
    publication: ContentPublication,
    item: ContentItem,
    translation: Optional[ContentTranslation],
) -> str:
    source = translation if translation is not None else item
    return f"{source.title}\n\n{source.body_text}"[:4000]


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
            text = _publication_text(publication, item, translation)
            # Photo delivery (MVP-014): confirmed assets, NEWEST first
            # (highest id = most recent upload — re-uploading a fixed photo
            # heals a failed delivery via retry). 1 photo → send_photo,
            # 2–10 → one send_media_group (caption on the first item), >10
            # is not reachable through the upload cap (defensive limit here).
            # ALL files are resolved and checked BEFORE the Telegram call:
            # a missing file fails the whole publication (no partial sends).
            photos = (
                (
                    await db.execute(
                        select(MediaAsset)
                        .where(
                            MediaAsset.content_item_id == item.id,
                            MediaAsset.rights_status == "confirmed",
                        )
                        .order_by(MediaAsset.id.desc())
                        .limit(MAX_PHOTOS_PER_POST)
                    )
                )
                .scalars()
                .all()
            )
            try:
                if not photos:
                    message = await bot.send_message(
                        chat_id=channel.chat_id, text=text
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
                        caption=text[:TELEGRAM_CAPTION_LIMIT],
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
                            caption=(
                                text[:TELEGRAM_CAPTION_LIMIT] if i == 0 else None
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
            except Exception as exc:  # Telegram/network/storage error → failed; retry_failed_publication requeues it
                publication.status = "failed"
                publication.blocked_reason = str(exc)[:255]
                await db.commit()
                failed += 1
    return {"delivered": delivered, "failed": failed}


async def retry_failed_publication(
    session: AsyncSession, publication_id: int
) -> Optional[ContentPublication]:
    """Requeue a failed delivery: failed -> approved (the bot loop delivers).

    Gates are NOT re-run — the material was already approved; a failed
    delivery is an operational (Telegram/network) state, not a compliance
    decision. Other statuses are not retryable (return None).
    """
    publication = (
        await session.execute(
            select(ContentPublication).where(ContentPublication.id == publication_id)
        )
    ).scalar_one_or_none()
    if publication is None or publication.status != "failed":
        return None
    publication.status = "approved"
    publication.blocked_reason = None
    await session.commit()
    await session.refresh(publication)
    return publication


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
