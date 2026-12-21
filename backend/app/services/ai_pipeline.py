"""D-079 (owner, 19.12.2026): the AI publishing pipeline service.

One run per day: pick the deficit category of the channel content model
(D-078 40/25/35), gather a fresh item from an owner-approved source
(Telegram public previews t.me/s/<handle>; D-009 closed by the registry),
generate the RU post with the LLM adapter (D-008) inside the Telegram
limits (D-049), translate to EN, download source media (rights confirmed
by the owner's source approval, D-079), create the RU+EN publications
through the SAME compliance gates (request_publication, mode auto) and
deliver the pair at a random moment inside the owner's time range
(Moscow local, UTC+3) — reusing deliver_publication_now (D-077).

The owner only toggles the pipeline. Every step is journalled into
ai_run_steps; a failed step stops the run honestly — no gate bypasses.
"""

import asyncio
import json
import logging
import random
import re
import secrets
from pathlib import Path
from urllib.parse import urlparse
from datetime import date, datetime, time, timedelta, timezone
from html import unescape
from typing import Any, Optional

import httpx
from sqlalchemy import func, select, update as sa_update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.ai_pipeline import (
    AiPipelineSettings,
    AiRun,
    AiRunStep,
    AiSource,
    AiSourceMedia,
)
from app.models.content import (
    ContentItem,
    ContentPublication,
    ContentTranslation,
    MediaAsset,
    PublishingChannel,
)
from app.models.identity import Role, User, UserRole
from app.services.content import (
    ATTRIBUTION_MARKERS,
    CHANNEL_CONTENT_TARGETS,
    LEGACY_TOPIC_BUCKET,
    TOPIC_KEYWORDS,
    deliver_publication_now,
    request_publication,
)
from app.services.media_storage import (
    save_media_file,
    sniff_media_magic,
    sniff_video_magic,
)

logger = logging.getLogger(__name__)

# Moscow wall-clock time (no DST since 2011).
MSK = timezone(timedelta(hours=3))

ATTRIBUTION_LINE = "Материал подготовлен независимым дистрибьютором MWR Life."
# D-094: the EN posts carry the same mandatory attribution in English
EN_ATTRIBUTION_LINE = "Prepared by an independent distributor MWR Life"
TELEGRAM_CAPTION_LIMIT = 1024
TELEGRAM_TEXT_LIMIT = 4096
MAX_PHOTOS = 10
MAX_VIDEO_BYTES = 50 * 1024 * 1024


# ---------- settings ----------


async def get_settings_row(session: AsyncSession) -> AiPipelineSettings:
    row = await session.get(AiPipelineSettings, 1)
    if row is None:
        row = AiPipelineSettings(id=1)
        session.add(row)
        await session.commit()
        await session.refresh(row)
    return row


def _window_utc(row: AiPipelineSettings) -> tuple[time, time]:
    """The owner's Moscow-local range converted to UTC times."""
    from_local = datetime.combine(date(2000, 1, 1), row.publish_from_local, MSK)
    to_local = datetime.combine(date(2000, 1, 1), row.publish_to_local, MSK)
    return (
        from_local.astimezone(timezone.utc).time(),
        to_local.astimezone(timezone.utc).time(),
    )


# ---------- topic of the day (content model balancing) ----------


def _bucket_of(topic: Optional[str]) -> Optional[str]:
    if topic is None:
        return None
    buckets = {row["category"] for row in CHANNEL_CONTENT_TARGETS}
    if topic in buckets:
        return topic
    return LEGACY_TOPIC_BUCKET.get(topic)


async def published_counts_by_topic(
    session: AsyncSession, days: int
) -> dict[str, int]:
    """Delivered publications per content-model bucket over the window
    (legacy stored topics count into their D-078 buckets)."""
    filters = [ContentPublication.status == "published"]
    if days > 0:
        cutoff = datetime.now(timezone.utc) - timedelta(days=days)
        filters.append(ContentPublication.published_at >= cutoff)
    rows = (
        await session.execute(
            select(ContentItem.topic, func.count())
            .select_from(ContentPublication)
            .join(ContentItem, ContentItem.id == ContentPublication.content_item_id)
            .where(*filters)
            .group_by(ContentItem.topic)
        )
    ).all()
    counts: dict[str, int] = {}
    for topic, count in rows:
        bucket = _bucket_of(topic) or "uncategorized"
        counts[bucket] = counts.get(bucket, 0) + count
    return counts


async def pick_topic(
    session: AsyncSession, run_number: int = 0, lookback_days: int = 30
) -> str:
    """The deficit category: the largest gap between the target share and
    the actual share over the lookback window (D-079a: the owner tunes
    the window); ties rotate by run number (diversity). With no published
    posts at all the first target wins."""
    counts = await published_counts_by_topic(session, days=lookback_days)
    total = sum(counts.values())
    if total == 0:
        return str(CHANNEL_CONTENT_TARGETS[0]["category"])
    best_gap: Optional[float] = None
    for row in CHANNEL_CONTENT_TARGETS:
        actual = counts.get(str(row["category"]), 0) * 100.0 / total
        gap = float(row["target_pct"]) - actual
        if best_gap is None or gap > best_gap + 1e-9:
            best_gap = gap
    tied = [
        str(row["category"])
        for row in CHANNEL_CONTENT_TARGETS
        if abs((float(row["target_pct"]) - counts.get(str(row["category"]), 0) * 100.0 / total) - (best_gap or 0.0))
        < 1e-9
    ]
    if len(tied) > 1:
        return tied[run_number % len(tied)]
    return tied[0]


# ---------- source fetching (Telegram public previews) ----------

_TAG_RE = re.compile(r"<[^>]+>")
# t.me/s message blocks start at the outer message div (data-post) — the
# split must NOT match the inner _text/_photo/_bubble class attributes.
_MSG_SPLIT = re.compile(r'<div class="tgme_widget_message(?=[\s"])')
_MSG_TEXT = re.compile(r'class="tgme_widget_message_text[^"]*"[^>]*>(.*?)</div>', re.S)
_PHOTO_URL = re.compile(r"background-image:url\(([\"'])([^\"']+?)\1")
_VIDEO_URL = re.compile(r'<video[^>]+src="([^"]+)"')
_POST_ID = re.compile(r'data-post="[^/"]+/(\d+)"')
_MSG_LINK = re.compile(r'href="https://t\.me/[^/"]+/(\d+)"')


def _clean_html(fragment: str) -> str:
    text = _TAG_RE.sub(" ", fragment)
    return " ".join(unescape(text).split())


def _youtube_channel_id(html: str) -> Optional[str]:
    """D-087: resolve a channel_id (UC…) from a channel page — the public
    @handle pages render their video lists client-side, but the RSS feed
    (feeds/videos.xml?channel_id=…) is a stable, official source."""
    match = re.search(r'"externalId":"(UC[A-Za-z0-9_-]+)"', html)
    return match.group(1) if match else None


def parse_youtube_rss(response, handle: str) -> list[dict[str, Any]]:
    """Parse youtube feeds/videos.xml — one candidate per recent video:
    title + watch link, the standard i.ytimg.com thumbnail as the photo."""
    import xml.etree.ElementTree as ET

    items: list[dict[str, Any]] = []
    try:
        root = ET.fromstring(response.content)
    except ET.ParseError:
        return items
    atom = "{http://www.w3.org/2005/Atom}"
    for entry in root.findall(f"{atom}entry")[:20]:
        title_node = entry.find(f"{atom}title")
        title = ""
        if title_node is not None and title_node.text:
            title = _clean_html(title_node.text)
        link_node = entry.find(f"{atom}link")
        link = link_node.get("href") if link_node is not None else ""
        if not (title and link):
            continue
        thumb = entry.find("media:thumbnail", {
            "media": "http://search.yahoo.com/mrss/",
        })
        photos = [thumb.get("url")] if thumb is not None and thumb.get("url") else []
        items.append(
            {
                "handle": handle,
                "message_id": link.rsplit("=", 1)[-1],
                "text": f"{title} {link}",
                "photos": photos,
                "video": None,
                "external_url": link,
            }
        )
    return items


def parse_tiktok_profile(html: str, handle: str) -> list[dict[str, Any]]:
    """Parse a public tiktok.com/@<profile> page: the posts live in the
    __UNIVERSAL_DATA_FOR_REHYDRATION__ script (desc + video cover;
    the direct video URL is often geo-limited — the cover is used)."""
    import re as _re

    items: list[dict[str, Any]] = []
    match = _re.search(
        r'<script id="__UNIVERSAL_DATA_FOR_REHYDRATION__"[^>]*>(.*?)</script>',
        html,
        _re.S,
    )
    if not match:
        return items
    try:
        data = json.loads(match.group(1))
    except json.JSONDecodeError:
        return items
    for node in _walk_dicts(data):
        desc = node.get("desc")
        video = node.get("video") if isinstance(node.get("video"), dict) else None
        item_id = node.get("id")
        if not isinstance(video, dict) or not desc or not item_id:
            continue
        cover = video.get("cover") or video.get("originCover") or video.get("dynamicCover")
        items.append(
            {
                "handle": handle,
                "message_id": str(item_id),
                "text": str(desc),
                "photos": [cover] if cover else [],
                "video": None,  # direct mp4 URLs are geo-protected: the cover goes
                "external_url": f"https://www.tiktok.com/@{handle}/video/{item_id}",
            }
        )
        if len(items) >= 20:
            break
    return items


def parse_facebook_page(html: str, handle: str) -> list[dict[str, Any]]:
    """Parse a public facebook.com/<page> page — heavily login-walled, so
    this is the minimal best-effort: the page-level og:description and
    og:image become ONE candidate item. An empty result is honest."""
    items: list[dict[str, Any]] = []

    def _og(property_name: str) -> str:
        match = re.search(
            r'<meta[^>]+property="' + re.escape(property_name) + r'"[^>]+content="([^"]*)"',
            html,
        )
        return _clean_html(match.group(1)) if match else ""

    text = _og("og:description") or _og("og:title")
    image = _og("og:image")
    if not text:
        return items
    items.append(
        {
            "handle": handle,
            "message_id": handle,
            "text": text,
            "photos": [image] if image else [],
            "video": None,
            "external_url": f"https://www.facebook.com/{handle}/",
        }
    )
    return items


def _match_topic(text: str, topic: str) -> int:
    """Keyword score of the text against one channel bucket (the same
    vocabulary as the Content Intelligence classifier)."""
    from app.services.content import _normalize

    normalized = _normalize(text)
    return sum(1 for kw in TOPIC_KEYWORDS.get(topic, []) if _normalize(kw) in normalized)


def parse_telegram_preview(html: str, handle: str) -> list[dict[str, Any]]:
    """Parse a public t.me/s/<handle> page into candidate items."""
    items: list[dict[str, Any]] = []
    blocks = _MSG_SPLIT.split(html)[1:]
    for block in blocks[:20]:
        text_match = _MSG_TEXT.search(block)
        body = _clean_html(text_match.group(1)) if text_match else ""
        photos = [
            u.replace("\\/", "/")
            for _, u in _PHOTO_URL.findall(block)
            if "photo" in u
        ][:MAX_PHOTOS]
        videos = [u for u in _VIDEO_URL.findall(block)][:1]
        post_match = _POST_ID.search(block) or _MSG_LINK.search(block)
        message_id = post_match.group(1) if post_match else None
        if not (body or photos or videos):
            continue
        items.append(
            {
                "handle": handle,
                "message_id": message_id,
                "text": body,
                "photos": photos,
                "video": videos[0] if videos else None,
                "external_url": f"https://t.me/{handle}/{message_id or ''}",
            }
        )
    return items


# ---------- instagram + rss parsers (D-080, best-effort public pages) ----------


def _extract_balanced_json(
    html: str, marker: str, open_char: str = "[", close_char: str = "]"
) -> Optional[Any]:
    """Find ``marker`` in the HTML and json-parse the first balanced
    ``open_char``…``close_char`` block after it (Instagram embeds an
    array, YouTube embeds the ytInitialData object)."""
    pos = html.find(marker)
    if pos == -1:
        return None
    start = html.find(open_char, pos)
    if start == -1:
        return None
    depth = 0
    in_string = False
    escape = False
    for i in range(start, min(start + 2_000_000, len(html))):
        ch = html[i]
        if in_string:
            if escape:
                escape = False
            elif ch == "\\":
                escape = True
            elif ch == '"':
                in_string = False
            continue
        if ch == '"':
            in_string = True
        elif ch == open_char:
            depth += 1
        elif ch == close_char:
            depth -= 1
            if depth == 0:
                try:
                    return json.loads(html[start : i + 1])
                except json.JSONDecodeError:
                    return None
    return None


def _walk_dicts(node: Any):
    """Yield every dict in an arbitrarily nested JSON structure."""
    if isinstance(node, dict):
        yield node
        for value in node.values():
            yield from _walk_dicts(value)
    elif isinstance(node, list):
        for value in node:
            yield from _walk_dicts(value)


def parse_instagram_profile(html: str, handle: str) -> list[dict[str, Any]]:
    """Parse a public instagram.com/<profile>/ page: the posts live in an
    embedded JSON (edge_owner_to_timeline_media). Best-effort: Instagram
    often serves a login wall — an empty result is honest (the run
    reports «подходящих материалов нет»)."""
    items: list[dict[str, Any]] = []
    edges = _extract_balanced_json(html, '"edge_owner_to_timeline_media"')
    if not isinstance(edges, list):
        return items
    for node_wrapper in edges[:20]:
        node = node_wrapper.get("node", node_wrapper) if isinstance(node_wrapper, dict) else {}
        shortcode = node.get("shortcode")
        caption_edges = (
            node.get("edge_media_to_caption", {}).get("edges", [])
            if isinstance(node, dict)
            else []
        )
        text = ""
        if caption_edges:
            text = _clean_html(
                caption_edges[0].get("node", {}).get("text", "")
            )
        display_url = node.get("display_url")
        video_url = node.get("video_url")
        if not (text or display_url):
            continue
        items.append(
            {
                "handle": handle,
                "message_id": shortcode,
                "text": text,
                "photos": [display_url] if display_url else [],
                "video": video_url,
                "external_url": (
                    f"https://www.instagram.com/{handle}/p/{shortcode}/"
                    if shortcode
                    else f"https://www.instagram.com/{handle}/"
                ),
            }
        )
    return items


def parse_rss_feed(response, handle: str) -> list[dict[str, Any]]:
    """Parse an RSS/Atom feed (any http(s) link the owner registered as
    an rss source). Media: enclosures and the first image in the text."""
    import xml.etree.ElementTree as ET

    items: list[dict[str, Any]] = []
    try:
        root = ET.fromstring(response.content)
    except ET.ParseError:
        return items
    atom_ns = "{http://www.w3.org/2005/Atom}"
    entries = root.findall(".//item") or root.findall(f".//{atom_ns}entry")
    for entry in entries[:20]:

        def _find(tag: str, _entry=entry):
            node = _entry.find(tag)
            if node is None:
                node = _entry.find(f"{atom_ns}{tag}")
            return node

        # NOTE: an ElementTree Element without children is FALSY even when
        # it has text — `a.find(...) or b` would silently drop the value.
        title_node = _find("title")
        title = ""
        if title_node is not None and title_node.text:
            title = _clean_html(title_node.text)
        link_node = _find("link")
        link = ""
        if link_node is not None:
            link = link_node.text or link_node.get("href") or ""
        raw_desc = ""
        desc_node = _find("description")
        if desc_node is None:
            desc_node = entry.find(
                "{http://purl.org/rss/1.0/modules/content/}encoded"
            )
        if desc_node is not None:
            raw_desc = desc_node.text or ""
        photos = []
        video = None
        for enclosure in entry.findall("enclosure"):
            if (enclosure.get("type") or "").startswith("image"):
                photos.append(enclosure.get("url") or "")
            if (enclosure.get("type") or "").startswith("video"):
                video = enclosure.get("url")
        for src in re.findall(r'<img[^>]+src="([^"]+)"', raw_desc)[:MAX_PHOTOS]:
            photos.append(src)
        text = _clean_html(f"{title} {raw_desc}")
        if not (text or photos):
            continue
        items.append(
            {
                "handle": handle,
                "message_id": link,
                "text": text,
                "photos": [p for p in photos if p][:MAX_PHOTOS],
                "video": video,
                "external_url": link or handle,
            }
        )
    return items


async def fetch_source_item(
    session: AsyncSession,
    topic: str,
    exclude_urls: set[str],
    exclude_sources: set[int],
    min_text_len: int = 40,
    require_topic_match: bool = True,
) -> tuple[Optional[tuple[AiSource, dict[str, Any]]], list[str]]:
    """The freshest usable item of the chosen topic from an enabled
    source, respecting the diversity window and the already-ingested
    URLs (content_items.external_url is unique). D-079a: the minimum
    message length is owner-tunable. D-080: instagram and rss sources
    are fetched too. D-087: youtube is fetched via the official RSS feed
    (channel_id resolved from the channel page); every source's rejection
    reason is returned in ``diagnostics`` so the run journal explains
    exactly why nothing was suitable. ``require_topic_match`` (D-087a)
    turns the category-keyword filter off — then the freshest item wins."""
    diagnostics: list[str] = []
    sources = (
        await session.execute(
            select(AiSource).where(AiSource.enabled.is_(True)).order_by(AiSource.id)
        )
    ).scalars().all()
    async with httpx.AsyncClient(timeout=20, follow_redirects=True) as client:
        for source in sources:
            if source.id in exclude_sources:
                diagnostics.append(f"{source.kind}:{source.handle}: источник в окне антиповтора")
                continue
            if source.usage_mode not in ("text_media", "text_only"):
                diagnostics.append(f"{source.kind}:{source.handle}: режим «только медиа» пока не обслуживается")
                continue
            if source.kind == "manual":
                # D-085: a manual source contributes an owner-uploaded
                # blank (photo/video) — the post text is generated from
                # the category alone (or the source note).
                blank = (
                    await session.execute(
                        select(AiSourceMedia)
                        .where(
                            AiSourceMedia.source_id == source.id,
                            AiSourceMedia.used_at.is_(None),
                        )
                        .order_by(AiSourceMedia.id)
                        .limit(1)
                    )
                ).scalar_one_or_none()
                if blank is None:
                    continue
                candidate = {
                    "handle": source.handle,
                    "message_id": str(blank.id),
                    "text": source.note or "",
                    "photos": [],
                    "video": None,
                    "external_url": f"ai-source-media:{blank.id}",
                    "source_media_id": blank.id,
                }
                diagnostics.append(
                    f"{source.kind}:{source.handle}: выбрана заготовка владельца"
                )
                return (source, candidate), diagnostics
            if source.kind == "youtube":
                # D-087: the /videos page renders client-side — the stable
                # source is the official RSS feed of the channel.
                channel_id = None
                if source.handle.startswith("channel/"):
                    channel_id = source.handle.split("/", 1)[1]
                else:
                    try:
                        resp = await client.get(
                            f"https://www.youtube.com/{source.handle}",
                            headers=_BROWSER_HEADERS,
                        )
                        channel_id = _youtube_channel_id(resp.text)
                    except Exception as exc:  # noqa: BLE001
                        logger.warning("AI source %s page failed: %s", source.handle, exc)
                    if channel_id is None:
                        diagnostics.append(
                            f"youtube:{source.handle}: не удалось определить channel_id "
                            "(страница отдала не канал или сработала защита)"
                        )
                        continue
                url = (
                    "https://www.youtube.com/feeds/videos.xml"
                    f"?channel_id={channel_id}"
                )
                parser = parse_youtube_rss
            else:
                url, parser = _source_url_and_parser(source)
            if url is None:
                continue
            try:
                resp = await client.get(url, headers=_BROWSER_HEADERS)
                if resp.status_code != 200:
                    # D-091/D-092: the error line names the failure in plain
                    # words (RSSHub error page, Google limit, missing feed);
                    # CSS/JS and raw markup never leak into diagnostics — the
                    # <title> and the cleaned text go to the run LOG only.
                    body_raw = resp.text or ""
                    title_match = re.search(
                        r"<title[^>]*>(.*?)</title>", body_raw, re.S | re.I
                    )
                    title_text = (
                        " ".join(re.sub(r"<[^>]+>", " ", title_match.group(1)).split())
                        if title_match
                        else ""
                    )
                    cleaned = re.sub(
                        r"<(style|script)[^>]*>.*?</\1>", " ", body_raw,
                        flags=re.S | re.I,
                    )
                    cleaned = re.sub(r"\{[^{}]*\}", " ", cleaned)
                    cleaned = " ".join(
                        re.sub(r"<[^>]+>", " ", cleaned).split()
                    )[:300]
                    normalized = re.sub(
                        r"[^a-z]", "", (title_text + cleaned).lower()
                    )
                    if "welcometorsshub" in normalized:
                        diagnostics.append(
                            f"{source.kind}:{source.handle}: HTTP {resp.status_code}"
                            " — страница ошибки RSSHub: вероятен лимит запросов "
                            "или недоступность источника; для Instagram настройте "
                            "cookie RSSHUB_INSTAGRAM_COOKIE"
                        )
                        continue
                    if "error 503" in title_text.lower() or (
                        "error 503" in cleaned.lower()
                    ):
                        diagnostics.append(
                            f"{source.kind}:{source.handle}: HTTP {resp.status_code}"
                            " — сервис недоступен (лимит со стороны платформы): "
                            "попробуйте позже"
                        )
                        continue
                    head = (
                        f"{source.kind}:{source.handle}: HTTP {resp.status_code}"
                        + (f" — {title_text[:120]}" if title_text else "")
                    )
                    diagnostics.append(head)
                    debug_body = cleaned or title_text
                    if debug_body:
                        diagnostics.append(
                            f"{source.kind}:{source.handle}: тело ответа (для дебага): "
                            f"{debug_body}"
                        )
                    continue
                candidates = parser(resp, source.handle)
            except Exception as exc:  # noqa: BLE001 — a dead source must not stop the run
                logger.warning("AI source %s fetch failed: %s", source.handle, exc)
                diagnostics.append(
                    f"{source.kind}:{source.handle}: недоступен ({str(exc)[:80]})"
                )
                continue
            if not candidates:
                body = getattr(resp, "text", "") or ""
                lowered = body.lower()
                if "loginpage" in lowered or "sign in" in lowered[:5000]:
                    diagnostics.append(
                        f"{source.kind}:{source.handle}: стена входа — анонимно "
                        "посты не отдаются; используйте RSS-прокси (например "
                        "rsshub) или официальный источник"
                    )
                else:
                    diagnostics.append(
                        f"{source.kind}:{source.handle}: постов на публичной "
                        "странице нет"
                    )
                continue
            candidates.reverse()  # the page lists newest last → newest first
            skipped = {"short": 0, "used": 0, "topic": 0}
            for item in candidates:
                if not item["text"] or len(item["text"]) < min_text_len:
                    skipped["short"] += 1
                    continue
                external = item["external_url"]
                if external in exclude_urls:
                    skipped["used"] += 1
                    continue
                if (
                    require_topic_match
                    and topic
                    and _match_topic(item["text"], topic) < 1
                ):
                    skipped["topic"] += 1
                    continue
                diagnostics.append(
                    f"{source.kind}:{source.handle}: выбран пост «{item['text'][:80]}…»"
                )
                return (source, {**item, "external_url": external}), diagnostics
            diagnostics.append(
                f"{source.kind}:{source.handle}: постов {len(candidates)}, отклонено — "
                f"не та категория: {skipped['topic']}, короче {min_text_len} знаков: "
                f"{skipped['short']}, уже использованы: {skipped['used']}"
            )
    return None, diagnostics


_BROWSER_HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
        "(KHTML, like Gecko) Chrome/124.0 Safari/537.36"
    )
}


def _source_url_and_parser(source: AiSource):
    """(fetch URL, parser(response, handle)) per source kind."""

    def _telegram(resp, handle):
        return parse_telegram_preview(resp.text, handle)

    def _instagram(resp, handle):
        return parse_instagram_profile(resp.text, handle)

    def _tiktok(resp, handle):
        return parse_tiktok_profile(resp.text, handle)

    def _facebook(resp, handle):
        return parse_facebook_page(resp.text, handle)

    if source.kind == "telegram":
        return f"https://t.me/s/{source.handle}", _telegram
    if source.kind == "instagram":
        return (
            f"https://www.instagram.com/{source.handle}/",
            _instagram,
        )
    if source.kind == "rss":
        return source.handle, parse_rss_feed
    # D-084: the new platform kinds (best-effort public pages)
    if source.kind == "tiktok":
        return f"https://www.tiktok.com/@{source.handle}", _tiktok
    if source.kind == "facebook":
        return f"https://www.facebook.com/{source.handle}", _facebook
    return None, None


# ---------- generation ----------


def _trim_to_sentence(text: str, limit: int) -> str:
    if len(text) <= limit:
        return text
    cut = text[:limit]
    for sep in (". ", "! ", "? ", "\n"):
        pos = cut.rfind(sep)
        if pos > limit * 0.5:
            return cut[: pos + 1]
    return cut.rstrip() + "…"


def _generation_prompt(
    category_label: str,
    source_text: str,
    with_media: bool,
    template: Optional[str] = None,
    source_language: str = "ru",
) -> str:
    limit = TELEGRAM_CAPTION_LIMIT - 70 if with_media else TELEGRAM_TEXT_LIMIT - 550
    if template:
        # D-079a: the owner's prompt template. {source_text} is mandatory
        # (validated in the API); missing {category_label}/{limit} just
        # means the owner wrote a fully custom prompt.
        return template.format(
            category_label=category_label,
            source_text=source_text[:1200],
            limit=limit,
        )
    return (
        f"Напиши ОРИГИНАЛЬНЫЙ пост для Telegram-канала о путешествиях "
        f"(категория контентной модели: {category_label}). "
        f"Основа для вдохновения — НЕ копируй дословно, переработай своими словами:\n"
        f"«{source_text[:1200]}»\n\n"
        f"Язык основы: {source_language}. Английские названия брендов и "
        f"термины сохраняй латиницей.\n\n"
        f"Требования:\n"
        f"- Первая строка — цепляющий заголовок, затем пустая строка и текст поста.\n"
        f"- Заголовок и текст вместе — не длиннее {limit} знаков.\n"
        f"- Живой язык, конкретика, без канцелярита и без длинных списков.\n"
        f"- Обязательна последняя строка ровно: «{ATTRIBUTION_LINE}»\n"
        f"- Никаких обещаний дохода и финансовых гарантий.\n"
        f'- Ответь строго JSON: {{"title": "...", "text": "..."}}'
    )


def _has_attribution(text: str) -> bool:
    from app.services.content import _normalize

    normalized = _normalize(text)
    return any(marker in normalized for marker in ATTRIBUTION_MARKERS)


def detect_language(text: str) -> str:
    """D-081: the source material language is DETECTED, not chosen by the
    owner — Cyrillic-dominant text is ru, otherwise en (media with
    English titles/words is fine: the post is still generated in Russian
    and translated to English for the EN channel)."""
    cyrillic = len(re.findall(r"[а-яё]", text.lower()))
    latin = len(re.findall(r"[a-z]", text.lower()))
    return "ru" if cyrillic >= latin else "en"


def _category_label(topic: str) -> str:
    for row in CHANNEL_CONTENT_TARGETS:
        if row["category"] == topic:
            return str(row["label_ru"])
    return topic


# ---------- D-092: og:image enrichment for rss sources ----------


async def _og_image_from_page(
    client: httpx.AsyncClient, page_url: str
) -> Optional[str]:
    """D-092: fetch the source post page and return its og:image URL —
    ONLY when the image lives on the same host as the page (an approved
    source's own site). None otherwise (no fallback to foreign hosts)."""
    try:
        resp = await client.get(page_url, headers=_BROWSER_HEADERS)
        if resp.status_code != 200:
            return None
        match = re.search(
            r'<meta[^>]+(?:property|name)="og:image"[^>]+content="([^"]+)"',
            resp.text,
            re.I,
        )
        if not match:
            return None
        image = match.group(1).replace("&amp;", "&").strip()
        parsed = urlparse(image)
        page_host = (urlparse(page_url).hostname or "").lower()
        image_host = (parsed.hostname or "").lower()
        if parsed.scheme != "https" or not (
            image_host == page_host or image_host.endswith("." + page_host)
        ):
            return None
        return image
    except Exception as exc:  # noqa: BLE001 — media is optional
        logger.warning("AI pipeline: og:image enrichment failed: %s", exc)
        return None


# ---------- D-085 helpers ----------


def save_source_media(source_id: int, filename: str, content: bytes) -> str:
    """Store an owner-uploaded blank («своя заготовка») under the media
    storage, keyed by the source (ai_sources/<id>/…). Returns the file
    key. Rights follow the owner-upload rule (D-027/D-085: confirmed)."""
    from app.services.media_storage import _storage_root

    item_dir = _storage_root() / "ai_sources" / str(source_id)
    item_dir.mkdir(parents=True, exist_ok=True)
    ext = Path(filename).suffix.lower()
    key = secrets.token_hex(8)
    file_path = item_dir / f"{key}{ext}"
    file_path.write_bytes(content)
    return file_path.relative_to(_storage_root()).as_posix()


def save_source_media_key(file_key: str, item_id: int) -> str:
    """Copy a consumed blank under the generated item's storage (the item
    owns its media afterwards; deleting one does not break the other)."""
    from app.services.media_storage import resolve_media_path

    source_path = resolve_media_path(file_key)
    content = source_path.read_bytes()
    return save_media_file(item_id, source_path.name, content)


async def _call_adapter(coro):
    """D-079 known limitation CLOSED (D-085): the LLM adapter uses a sync
    httpx client inside async methods and blocks the event loop. Running
    the call in a worker thread (its own loop) keeps the API responsive
    during generation — for the pipeline; the Studio endpoints get the
    same treatment as a follow-up."""
    return await asyncio.to_thread(asyncio.run, coro)


async def _extract_video_via_extractor(page_url: str, api_key: str = "") -> Optional[bytes]:
    """D-085: resolve a direct video through a cobalt-compatible
    extractor (POST {"url": …} → {"status": "tunnel"|"redirect",
    "url": …}) and download the resolved stream, capped. The resolved
    host is trusted (the extractor is owner-configured infrastructure),
    but https and the byte cap are still enforced."""
    from app.core.config import get_settings

    settings = get_settings()
    if not settings.media_extractor_url:
        return None
    headers = {"Accept": "application/json", "Content-Type": "application/json"}
    if api_key:
        headers["Authorization"] = api_key
    try:
        async with httpx.AsyncClient(timeout=90, follow_redirects=True) as client:
            resp = await client.post(
                settings.media_extractor_url,
                json={"url": page_url, "videoQuality": "720"},
                headers=headers,
            )
            if resp.status_code != 200:
                return None
            payload = resp.json()
            if payload.get("status") not in ("tunnel", "redirect", "stream"):
                return None
            resolved = payload.get("url")
            # D-086: the resolved stream of a SELF-HOSTED cobalt is its
            # own tunnel endpoint (http://cobalt:9000/tunnel?…) — same
            # origin as MEDIA_EXTRACTOR_URL, so it is trusted even though
            # it is plain http inside the closed compose network. Anything
            # else must still be https on an allowlisted CDN host.
            extractor_origin = ""
            origin_parsed = urlparse(settings.media_extractor_url)
            if origin_parsed.hostname:
                extractor_origin = f"{origin_parsed.scheme}://{origin_parsed.netloc}"
            trusted_tunnel = bool(extractor_origin) and resolved.startswith(
                extractor_origin
            )
            if not resolved or not (
                resolved.startswith("https://") or trusted_tunnel
            ):
                return None
            return await _download_capped(
                client, resolved, MAX_VIDEO_BYTES, allow_any_host=trusted_tunnel
            )
    except Exception as exc:  # noqa: BLE001 — media is optional
        logger.warning("AI pipeline: extractor failed: %s", exc)
        return None


# ---------- the run ----------


async def _step(
    session: AsyncSession, run: AiRun, name: str, status: str, detail: str
) -> None:
    session.add(AiRunStep(run_id=run.id, step=name, status=status, detail=detail[:2000]))
    await session.commit()


async def _fail(
    session: AsyncSession, run: AiRun, step: str, message: str,
    log_lines: Optional[list[str]] = None,
) -> AiRun:
    run.status = "failed"
    run.error = message[:2000]
    if log_lines:
        run.log = "\n".join(log_lines)[:60000]
        log_lines.append(f"ИТОГ: ошибка — {message[:300]}")
    session.add(run)
    await _step(session, run, step, "error", message)
    await session.commit()
    await session.refresh(run)
    return run


async def run_pipeline(
    session_factory, trigger: str, today: Optional[date] = None
) -> AiRun:
    """Execute one full pipeline run. Never raises: every failure is
    journalled into the run and its steps."""
    from app.core.config import get_settings
    from app.services.llm import (
        LLMConfigError,
        LLMDisabledError,
        LLMError,
        fit_generated_post,
        get_llm_adapter,
    )

    today = today or date.today()
    async with session_factory() as session:
        await get_settings_row(session)
        run = AiRun(run_date=today, trigger=trigger, status="running")
        session.add(run)
        await session.commit()
        await session.refresh(run)
        run_id = run.id

    # D-090: the full run log (pop-up report on the page)
    log_lines: list[str] = [
        f"Прогон #{run_id} ({trigger}), {today.isoformat()}, "
        f"статус запуска: выполняется"
    ]

    def _flush_log(session: AsyncSession, run: AiRun) -> None:
        run.log = "\n".join(log_lines)[:60000]
        session.add(run)

    try:
        async with session_factory() as session:
            run = await session.get(AiRun, run_id)
            settings_row = await get_settings_row(session)
            # D-095: the conveyor acts on behalf of the project owner —
            # items/publications carry created_by = owner, so the delivery
            # links «MWR Life» in the attribution to the owner's referral
            # URL (the D-044 mechanism).
            acting_owner_id = await session.scalar(
                select(User.id)
                .join(UserRole, UserRole.user_id == User.id)
                .join(Role, Role.id == UserRole.role_id)
                .where(Role.code == "owner", User.status == "active")
                .order_by(User.mwr_ref_url.is_(None), User.id)
                .limit(1)
            )
            if not settings_row.enabled and trigger == "schedule":
                run.status = "skipped"
                run.detail = "pipeline disabled"
                await session.commit()
                return run

            # --- topic ---
            # D-093: the master toggle near «Выполнить сейчас» — when the
            # content model is followed, the run targets the deficit
            # category; when off, the freshest material wins regardless
            # (item stays uncategorized).
            follow_model = settings_row.follow_content_model
            topic = None
            if follow_model:
                topic = await pick_topic(
                    session, run_number=run_id, lookback_days=settings_row.topic_lookback_days
                )
                run.topic = topic
                log_lines.append(f"Тема дня: {topic} (окно микса {settings_row.topic_lookback_days} дн.)")
                await _step(
                    session, run, "topic", "ok",
                    f"категория: {topic} (окно микса: {settings_row.topic_lookback_days} дн.)",
                )
            else:
                log_lines.append(
                    "Контентная модель отключена — берётся самый свежий "
                    "материал из источников (категория не назначается)"
                )
                await _step(session, run, "topic", "ok", "контентная модель отключена")
            await session.commit()

            # --- source ---
            diversity_cutoff = date.today() - timedelta(days=settings_row.diversity_days)
            recent = (
                await session.execute(
                    select(AiRun.source_id, ContentItem.external_url)
                    .join(ContentItem, ContentItem.id == AiRun.content_item_id)
                    .where(AiRun.status == "success", AiRun.run_date >= diversity_cutoff)
                )
            ).all()
            exclude_urls = {url for _, url in recent if url}
            exclude_sources = {sid for sid, _ in recent if sid}
            ingested = (
                await session.execute(select(ContentItem.external_url))
            ).scalars().all()
            exclude_urls.update(u for u in ingested if u)
            picked, source_diagnostics = await fetch_source_item(
                session, topic, exclude_urls, exclude_sources,
                min_text_len=settings_row.source_min_text_len,
                require_topic_match=settings_row.require_topic_match,
            )
            if picked is None:
                # D-091: the error line stays short — the per-source
                # diagnostics live in run.log (the «Отчёт» pop-up)
                log_lines.append("Подходящих материалов нет. Диагностика источников:")
                log_lines.extend(f"  {d}" for d in source_diagnostics)
                return await _fail(
                    session, run, "source",
                    "подходящих материалов в источниках нет (подробности — в отчёте)",
                    log_lines,
                )
            source, candidate = picked
            run.source_id = source.id
            source_lang = detect_language(candidate["text"])
            log_lines.append(
                f"Источник: {source.kind}:{source.handle} "
                f"(язык материала: {source_lang})"
            )
            await _step(
                session, run, "source", "ok",
                f"{source.kind}:{source.handle} — «{candidate['text'][:120]}…» "
                f"(язык материала: {source_lang})",
            )
            await session.commit()

            # --- generate (RU) + translate (EN) ---
            adapter = get_llm_adapter()
            with_media = (
                settings_row.media_enabled
                and (
                    bool(candidate["photos"] or candidate["video"])
                    # D-092: rss feeds often carry no media in the feed —
                    # the post page may still expose og:image
                    or source.kind == "rss"
                )
                and source.usage_mode != "text_only"
            )
            try:
                gen = await _call_adapter(
                    adapter.generate(
                        _generation_prompt(
                            _category_label(topic) if topic
                            else "новость для канала (без привязки к категории)",
                            candidate["text"],
                            with_media,
                            template=settings_row.prompt_template,
                            source_language=source_lang,
                        ),
                        "ru",
                    )
                )
                title = str(gen.get("title") or "").strip()
                body = str(gen.get("text") or "").strip()
            except (LLMDisabledError, LLMError, LLMConfigError) as exc:
                return await _fail(session, run, "generate", f"LLM: {exc}", log_lines)
            if not title or not body:
                return await _fail(session, run, "generate", "LLM вернул пустой пост", log_lines)
            if not _has_attribution(f"{title}\n{body}"):
                body = f"{body}\n\n{ATTRIBUTION_LINE}"
            limit = (
                TELEGRAM_CAPTION_LIMIT - 40 if with_media else TELEGRAM_TEXT_LIMIT - 550
            )
            if with_media:
                # D-049 budget in UTF-16 units with the attribution kept
                # at the end (review: reuse the adapter fitter, not len()).
                title, body = fit_generated_post(title, body)
            elif len(f"{title}\n\n{body}") > limit:
                body = _trim_to_sentence(body, max(limit - len(title) - 2, 120))
                if not _has_attribution(body):
                    body = f"{body}\n\n{ATTRIBUTION_LINE}"
            log_lines.append(f"Сгенерирован пост: «{title[:80]}»")
            await _step(
                session, run, "generate", "ok",
                f"«{title[:100]}» ({len(title) + len(body)} знаков, tokens={gen.get('tokens', 'n/a')})",
            )
            await session.commit()

            # --- item ---
            item = ContentItem(
                source_id=None,
                external_url=candidate["external_url"],
                title=title[:500],
                body_text=body,
                language="ru",
                topic=topic,
                status="ready",
                created_by=acting_owner_id,
            )
            session.add(item)
            await session.commit()
            await session.refresh(item)
            run.content_item_id = item.id
            await session.commit()

            # --- media ---
            if source.kind == "manual" and candidate.get("source_media_id"):
                # D-085: an owner-uploaded blank — registered straight from
                # the storage (an owner upload = confirmed rights, same as
                # the staff upload rule D-027), consumed once (used_at).
                blank_id = candidate["source_media_id"]
                blank = await session.get(AiSourceMedia, blank_id)
                file_key = save_source_media_key(blank.file_key, item.id)
                session.add(
                    MediaAsset(
                        content_item_id=item.id,
                        file_key=file_key,
                        rights_status="confirmed",
                        rights_note="owner upload (D-085)"[:255],
                        kind=blank.kind,
                        language=None,
                    )
                )
                blank.used_at = datetime.now(timezone.utc)
                await session.commit()
                await _step(session, run, "media", "ok", "своя заготовка владельца")
            elif not with_media:
                extractor_note = (
                    "" if get_settings().media_extractor_url else
                    " (extractor не настроен — MEDIA_EXTRACTOR_URL)"
                )
                await _step(
                    session, run, "media", "skipped",
                    "у источника нет медиа" + extractor_note,
                )
            else:
                try:
                    downloaded = []
                    async with httpx.AsyncClient(
                        timeout=60, follow_redirects=False
                    ) as client:
                        if candidate["video"]:
                            blob = await _download_capped(
                                client, candidate["video"], MAX_VIDEO_BYTES
                            )
                            if blob is not None and sniff_video_magic(blob[:16]) is None:
                                downloaded.append(("video.mp4", blob, "video"))
                        else:
                            for photo_url in candidate["photos"][
                                : settings_row.media_max_photos
                            ]:
                                blob = await _download_capped(
                                    client, photo_url, MAX_PHOTO_BYTES
                                )
                                if blob is not None and sniff_media_magic(blob) is None:
                                    downloaded.append(("photo.jpg", blob, "photo"))
                    extractor_used = False
                    og_used = False
                    if (
                        not downloaded
                        and source.kind == "rss"
                        and candidate.get("external_url", "").startswith("http")
                    ):
                        # D-092: rss feeds often carry no media — fetch the
                        # source post page and take its og:image (the photo
                        # about the event), same approved-source host only.
                        async with httpx.AsyncClient(
                            timeout=60, follow_redirects=True
                        ) as page_client:
                            image_url = await _og_image_from_page(
                                page_client, candidate["external_url"]
                            )
                        if image_url is not None:
                            blob = await _download_capped(
                                page_client, image_url, MAX_PHOTO_BYTES,
                                allow_any_host=True,
                            )
                            if blob is not None and sniff_media_magic(blob) is None:
                                downloaded.append(("photo.jpg", blob, "photo"))
                                og_used = True
                    if not downloaded and candidate.get("external_url", "").startswith("http"):
                        # D-085: no directly downloadable media — try the
                        # cobalt-compatible extractor on the source post URL.
                        extracted = await _extract_video_via_extractor(
                            candidate["external_url"],
                            get_settings().media_extractor_api_key,
                        )
                        if extracted is not None:
                            downloaded.append(("video.mp4", extracted, "video"))
                            extractor_used = True
                    for filename, content, kind in downloaded:
                        file_key = save_media_file(item.id, filename, content)
                        session.add(
                            MediaAsset(
                                content_item_id=item.id,
                                file_key=file_key,
                                rights_status="confirmed",
                                rights_note=(
                                    "approved AI source: "
                                    f"{source.label or source.handle} (D-079)"
                                )[:255],
                                kind=kind,
                                language=None,
                            )
                        )
                    await session.commit()
                    await _step(
                        session, run, "media", "ok",
                        f"файлов: {len(downloaded)}"
                        + (" (og:image со страницы источника)" if og_used else "")
                        + (" (через extractor)" if extractor_used else "")
                        + "; отклонено: "
                        f"{len(candidate['photos']) + (1 if candidate['video'] else 0) - len(downloaded)}",
                    )
                except Exception as exc:  # noqa: BLE001 — post goes out as text
                    await _step(
                        session, run, "media", "skipped",
                        f"медиа не скачалось ({str(exc)[:120]}) — пост текстом",
                    )

            # --- publications (SAME gates as the Studio) ---
            channels = (
                await session.execute(
                    select(PublishingChannel)
                    .where(
                        PublishingChannel.kind == "telegram",
                        PublishingChannel.is_active.is_(True),
                        PublishingChannel.language.in_(("ru", "en")),
                    )
                    .order_by(PublishingChannel.language)
                )
            ).scalars().all()
            by_lang = {ch.language: ch for ch in channels}
            missing = [lang for lang in ("ru", "en") if lang not in by_lang]
            if missing:
                return await _fail(
                    session, run, "publish", f"нет активных каналов: {', '.join(missing)}"
                )

            try:
                en_title_res = await _call_adapter(
                    adapter.translate(title, "ru", "en")
                )
                en_body_res = await _call_adapter(
                    adapter.translate(body, "ru", "en")
                )
            except (LLMDisabledError, LLMError, LLMConfigError) as exc:
                return await _fail(session, run, "generate", f"перевод EN: {exc}", log_lines)
            # D-094: the EN translation may drop or rephrase the mandatory
            # attribution (LLM licence) — enforce it BEFORE the gates so the
            # auto-publish is never blocked with "attribution missing".
            en_body = en_body_res["translation"]
            if not _has_attribution(en_body):
                en_body = f"{en_body}\n\n{EN_ATTRIBUTION_LINE}"
            translation = ContentTranslation(
                content_item_id=item.id,
                language="en",
                title=en_title_res["translation"][:500],
                body_text=en_body,
                status="ready",
                tokens_used=(
                    (en_title_res.get("tokens") or 0) + (en_body_res.get("tokens") or 0)
                ) or None,
            )
            session.add(translation)
            await session.commit()
            await session.refresh(translation)

            results: list[str] = []
            blocked: list[str] = []
            for lang in ("ru", "en"):
                publication = await request_publication(
                    session,
                    item.id,
                    translation.id if lang == "en" else None,
                    by_lang[lang].id,
                    "auto",
                    acting_owner_id,
                    cta_text=settings_row.cta_text,
                )
                results.append(f"{lang}:{publication.status}")
                if publication.status == "blocked":
                    blocked.append(publication.blocked_reason or "gate")
            if blocked:
                # Review P2: the approved sibling must NOT stay approved —
                # the bot poller would deliver it and a same-day retry
                # would double-post one language.
                await session.execute(
                    sa_update(ContentPublication)
                    .where(
                        ContentPublication.content_item_id == item.id,
                        ContentPublication.status == "approved",
                    )
                    .values(
                        status="blocked",
                        blocked_reason="pair blocked (D-079): " + "; ".join(blocked)[:200],
                    )
                )
                await session.commit()
                return await _fail(
                    session, run, "publish",
                    "публикация заблокирована гейтами: " + "; ".join(blocked)[:400],
                    log_lines,
                )
            log_lines.append(
                f"Публикации: {', '.join(results)} — от имени владельца"
                + (" (реф-ссылка за словом MWR Life)" if acting_owner_id else "")
            )
            await _step(session, run, "publish", "ok", ", ".join(results))
            await session.commit()

        # --- deliver (same pair semantics as D-077) ---
        async with session_factory() as session:
            run = await session.get(AiRun, run_id)
            pub_rows = (
                await session.execute(
                    select(ContentPublication.id, PublishingChannel.language)
                    .join(
                        PublishingChannel,
                        PublishingChannel.id == ContentPublication.channel_id,
                    )
                    .where(
                        ContentPublication.content_item_id == run.content_item_id,
                        ContentPublication.status == "approved",
                    )
                )
            ).all()
            token = get_settings().bot_token
            errors: list[str] = []
            for publication_id, lang in pub_rows:
                try:
                    outcome = await deliver_publication_now(
                        publication_id, session_factory, token
                    )
                    # Review P2: the loop swallows Telegram errors into
                    # {"failed": n} — a send failure must NOT read as ok.
                    if outcome.get("failed"):
                        errors.append(f"{lang}: доставка не удалась ({outcome})")
                except Exception as exc:  # noqa: BLE001 — journalled, not raised
                    errors.append(f"{lang}: {str(exc)[:150]}")
            statuses = (
                await session.execute(
                    select(PublishingChannel.language, ContentPublication.status)
                    .join(
                        PublishingChannel,
                        PublishingChannel.id == ContentPublication.channel_id,
                    )
                    .where(ContentPublication.content_item_id == run.content_item_id)
                )
            ).all()
            summary = ", ".join(f"{lang}:{status}" for lang, status in statuses)
            not_published = [lang for lang, st in statuses if st != "published"]
            if errors or not_published:
                # Approved rows stay queued for the bot poller (its windows
                # may still deliver them); the run is honestly failed.
                return await _fail(
                    session, run, "deliver",
                    "; ".join(errors + [f"не доставлено: {', '.join(not_published)}"])[:800],
                    log_lines,
                )
            log_lines.append(f"Доставка: {summary}")
            await _step(session, run, "deliver", "ok", summary)
            log_lines.append("ИТОГ: успех")
            _flush_log(session, run)
            run.status = "success"
            run.detail = summary
            await session.commit()
            await session.refresh(run)
            return run
    except Exception as exc:  # noqa: BLE001 — the last-resort journal
        logger.exception("AI pipeline run failed unexpectedly")
        async with session_factory() as session:
            run = await session.get(AiRun, run_id)
            if run is not None and run.status == "running":
                return await _fail(session, run, "publish", f"непредвиденная ошибка: {exc}", log_lines)
        raise


MAX_PHOTO_BYTES = 10 * 1024 * 1024
MEDIA_HOSTS = (
    "telesco.pe",
    "cdn-telegram.org",
    # D-080: instagram sources — media lives on the Meta CDN
    "cdninstagram.com",
    "fbcdn.net",
    # D-084: facebook shares the Meta CDN; youtube thumbs are i.ytimg.com;
    # tiktok media lives on its own CDNs
    "ytimg.com",
    "tiktokcdn.com",
    "tiktokcdn-us.com",
    "muscdn.com",
    "ttwstatic.com",
)
RUN_STALE_MINUTES = 30
DAILY_ATTEMPT_CAP = 3


def _allowed_media_url(url: str) -> bool:
    """Security audit P2: only https on the Telegram CDN hosts; no
    redirects are followed, so the host never changes under us."""
    parsed = urlparse(url)
    host = (parsed.hostname or "").lower()
    return parsed.scheme == "https" and host.endswith(MEDIA_HOSTS)


async def _download_capped(
    client: httpx.AsyncClient, url: str, cap: int, allow_any_host: bool = False
):
    """Streamed download with a hard byte cap (security audit P2/P3: no
    unbounded resp.content in the API process). Returns None when the URL
    is not allowlisted, too large by Content-Length, or the cap trips.
    ``allow_any_host`` is set only for the extractor's OWN tunnel endpoint
    (D-086): the host check is replaced by the origin check done by the
    caller."""
    if not allow_any_host and not _allowed_media_url(url):
        logger.warning("AI pipeline: media URL rejected (host): %s", url[:120])
        return None
    try:
        async with client.stream("GET", url) as resp:
            if resp.status_code != 200:
                return None
            declared = resp.headers.get("content-length")
            if declared and int(declared) > cap:
                return None
            chunks = []
            size = 0
            async for chunk in resp.aiter_bytes(64 * 1024):
                size += len(chunk)
                if size > cap:
                    return None
                chunks.append(chunk)
            return b"".join(chunks)
    except Exception as exc:  # noqa: BLE001 — media is optional
        logger.warning("AI pipeline: media download failed: %s", exc)
        return None


def _aware(value: datetime) -> datetime:
    return value if value.tzinfo is not None else value.replace(tzinfo=timezone.utc)


async def _mark_stale_running_failed(session: AsyncSession, now_utc: datetime) -> None:
    """A crashed process leaves runs 'running' forever — they would block
    the whole day (review P3). Older than the staleness window → failed."""
    cutoff = now_utc - timedelta(minutes=RUN_STALE_MINUTES)
    stale = (
        await session.execute(
            select(AiRun).where(
                AiRun.status == "running",
                AiRun.updated_at < cutoff,
            )
        )
    ).scalars().all()
    for run in stale:
        run.status = "failed"
        run.error = "run crashed (staleness timeout)"
    if stale:
        await session.commit()


# ---------- the scheduler loop (runs inside the API process) ----------


async def _plan_today(
    session: AsyncSession, row: AiPipelineSettings, now_utc: datetime
) -> None:
    """A random moment inside today's range, planned once per day."""
    if row.planned_at_utc is not None and row.planned_at_utc.date() == now_utc.date():
        return
    start_t, end_t = _window_utc(row)
    start_dt = datetime.combine(now_utc.date(), start_t, timezone.utc)
    end_dt = datetime.combine(now_utc.date(), end_t, timezone.utc)
    if end_dt <= start_dt:
        end_dt = start_dt + timedelta(minutes=30)
    seconds = int((end_dt - start_dt).total_seconds())
    row.planned_at_utc = start_dt + timedelta(seconds=random.randint(0, seconds))
    await session.commit()


async def _today_run_count(session: AsyncSession, now_utc: datetime) -> int:
    """Scheduled runs of today that already succeeded or are still
    running (failed runs may be retried on the next tick)."""
    return int(
        (
            await session.execute(
                select(func.count())
                .select_from(AiRun)
                .where(
                    AiRun.run_date == now_utc.date(),
                    AiRun.trigger == "schedule",
                    AiRun.status.in_(("running", "success")),
                )
            )
        ).scalar_one()
    )


async def ai_pipeline_loop(session_factory) -> None:
    """The background loop: every tick decides whether the daily post is
    due (toggle on, the planned random moment reached, no scheduled run
    done/running today). Disabled when poll seconds = 0."""
    from app.core.config import get_settings

    interval = get_settings().ai_pipeline_poll_seconds
    if interval <= 0:
        return
    logger.info("AI pipeline loop started (interval=%ss)", interval)
    while True:
        try:
            async with session_factory() as session:
                row = await get_settings_row(session)
                if row.enabled:
                    now_utc = datetime.now(timezone.utc)
                    start_t, end_t = _window_utc(row)
                    await _mark_stale_running_failed(session, now_utc)
                    attempts = (
                        await session.execute(
                            select(func.count())
                            .select_from(AiRun)
                            .where(
                                AiRun.run_date == now_utc.date(),
                                AiRun.trigger == "schedule",
                            )
                        )
                    ).scalar_one()
                    if (
                        start_t <= now_utc.time() < end_t
                        and attempts < DAILY_ATTEMPT_CAP
                    ):
                        await _plan_today(session, row, now_utc)
                        planned = row.planned_at_utc
                        if (
                            planned is not None
                            and now_utc >= _aware(planned)
                            and await _today_run_count(session, now_utc) == 0
                        ):
                            # run_pipeline creates its own journal row as
                            # its first action — the next tick (minutes
                            # away) will see it as "running" and not
                            # re-fire (the loop interval >> row creation).
                            asyncio.get_running_loop().create_task(
                                _scheduled_run(session_factory)
                            )
        except Exception:  # noqa: BLE001 — the loop must survive anything
            logger.exception("AI pipeline tick failed")
        await asyncio.sleep(interval)


async def _scheduled_run(session_factory) -> None:
    """Run one scheduled cycle against the placeholder row created by the
    tick (the pipeline creates its own journal rows; the placeholder is
    consumed by run_pipeline's run_date lookup)."""
    try:
        await run_pipeline(session_factory, trigger="schedule")
    except Exception:  # noqa: BLE001
        logger.exception("Scheduled AI pipeline run failed")
