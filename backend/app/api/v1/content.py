"""Content Intelligence endpoints (MVP-008).

All routes are staff-only (content:read / content:manage / content:publish
— RBAC v6, D-024 pattern). Delivery of approved publications happens in the
bot outbox loop (process_pending_publications).
"""

import json

from datetime import date, datetime, timedelta, timezone

from fastapi import APIRouter, Depends, HTTPException, Query, status
from fastapi.responses import FileResponse
from sqlalchemy import func, or_, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm.exc import StaleDataError

from app.core.config import get_settings
from app.core.auth import (
    Principal,
    ServicePrincipal,
    get_principal,
    require_permission,
    user_permissions,
)
from app.core.db import get_session, get_session_factory
from app.models.audience import AiResult
from app.models.identity import User
from app.models.content import (
    CampaignExpense,
    ContentItem,
    ContentPublication,
    ContentSource,
    ContentTranslation,
    MediaAsset,
    PublishingChannel,
    SchedulerTask,
)
from app.models.identity import Role, User
from app.models.marketing import ShareLink
from app.services.access import (
    managed_team_ids,
    managed_team_user_ids,
    user_role_codes,
)
from app.schemas.expenses import ExpenseIn, ExpenseOut
from app.schemas.content import (
    AiDraftIn,
    AiGenerateIn,
    ChannelIn,
    ChannelOut,
    ChannelWindowPatch,
    ClassifyOut,
    ClassifyRequest,
    IngestIn,
    IngestOut,
    ItemIn,
    ItemListOut,
    ItemOut,
    MediaIn,
    MediaOut,
    MediaPatch,
    PublicationIn,
    PublicationListOut,
    PublicationOut,
    PublicationSingleOut,
    SchedulerTaskIn,
    SchedulerTaskOut,
    SchedulerTaskPatch,
    SchedulerSummaryOut,
    SourceIn,
    SourceOut,
    SourcePatch,
    TranslationIn,
    TranslationListOut,
    TranslationOut,
)
from app.services.media_storage import resolve_media_path
from app.services.llm import LLMConfigError, LLMDisabledError, LLMError, get_llm_adapter
from app.services.content import (
    ai_draft_translation,
    auto_draft_second_language,
    classify_content,
    default_rss_fetcher,
    deliver_publication_now,
    ingest_source,
    request_publication,
    resend_publication,
    approve_publications_together,
    delete_content_item_everywhere,
    pending_delivery_problems,
    set_publication_status,
    upsert_translation,
)

router = APIRouter()


def _actor_id(principal: Principal) -> int | None:
    """NULL actor = trusted service principal (bot/pipeline)."""
    return None if isinstance(principal, ServicePrincipal) else principal.user.id


def _actor_id(principal: Principal) -> int | None:
    return None if isinstance(principal, ServicePrincipal) else principal.user.id


def _value_error_422(exc: ValueError) -> HTTPException:
    return HTTPException(
        status_code=status.HTTP_422_UNPROCESSABLE_CONTENT, detail=str(exc)
    )


# --- Sources (registry starts EMPTY, D-009) ---


@router.get("/content/sources", response_model=list[SourceOut],
            dependencies=[Depends(require_permission("content:read"))])
async def list_sources(session: AsyncSession = Depends(get_session)) -> list[SourceOut]:
    rows = await session.execute(select(ContentSource).order_by(ContentSource.id))
    return [SourceOut.model_validate(r) for r in rows.scalars().all()]


@router.post("/content/sources", response_model=SourceOut, status_code=201,
             dependencies=[Depends(require_permission("content:manage"))])
async def create_source(
    payload: SourceIn,
    principal: Principal = Depends(get_principal),
    session: AsyncSession = Depends(get_session),
) -> SourceOut:
    source = ContentSource(
        **payload.model_dump(), created_by=_actor_id(principal)
    )
    session.add(source)
    try:
        await session.commit()
    except IntegrityError as exc:
        await session.rollback()
        raise HTTPException(status.HTTP_409_CONFLICT, "Source code already exists") from exc
    await session.refresh(source)
    return SourceOut.model_validate(source)


@router.patch("/content/sources/{source_id}", response_model=SourceOut,
              dependencies=[Depends(require_permission("content:manage"))])
async def patch_source(
    source_id: int,
    payload: SourcePatch,
    session: AsyncSession = Depends(get_session),
) -> SourceOut:
    source = (
        await session.execute(select(ContentSource).where(ContentSource.id == source_id))
    ).scalar_one_or_none()
    if source is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Source not found")
    changes = payload.model_dump(exclude_unset=True)
    if "name" in changes and changes["name"] is None:
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_CONTENT, "name cannot be null"
        )
    for key, value in changes.items():
        setattr(source, key, value)
    await session.commit()
    await session.refresh(source)
    return SourceOut.model_validate(source)


# --- Ingestion ---


@router.post("/content/pipeline/ingest", response_model=IngestOut,
             dependencies=[Depends(require_permission("content:manage"))])
async def run_ingestion(
    payload: IngestIn | None = None,
    session: AsyncSession = Depends(get_session),
) -> IngestOut:
    """Fetch + dedupe items for active RSS sources (or one given source).

    The network fetcher is the default RSS adapter; offline checks inject a
    fake fetcher at the service layer.
    """
    query = select(ContentSource).where(
        ContentSource.is_active.is_(True), ContentSource.kind == "rss"
    )
    if payload is not None and payload.source_id is not None:
        query = query.where(ContentSource.id == payload.source_id)
    sources = (await session.execute(query)).scalars().all()
    results = []
    for source in sources:
        try:
            outcome = await ingest_source(session, source, default_rss_fetcher)
        except Exception as exc:  # network/parse error → per-source failure
            results.append({"source": source.code, "error": str(exc)[:200]})
            continue
        results.append({"source": source.code, **outcome})
    return IngestOut(sources=results)


# --- Items ---


@router.get("/content/items", response_model=ItemListOut,
            dependencies=[Depends(require_permission("content:read"))])
async def list_items(
    session: AsyncSession = Depends(get_session),
    item_status: str | None = Query(None, alias="status"),
    source_id: int | None = None,
    limit: int = Query(50, ge=1, le=200),
    offset: int = Query(0, ge=0),
) -> ItemListOut:
    filters = []
    if item_status:
        filters.append(ContentItem.status == item_status)
    if source_id:
        filters.append(ContentItem.source_id == source_id)
    total = await session.scalar(
        select(func.count()).select_from(ContentItem).where(*filters)
    )
    rows = await session.execute(
        select(ContentItem)
        .where(*filters)
        .order_by(ContentItem.id.desc())
        .limit(limit)
        .offset(offset)
    )
    return ItemListOut(
        total=total or 0,
        items=[ItemOut.model_validate(r) for r in rows.scalars().all()],
    )


@router.get("/content/items/{item_id}", response_model=ItemOut,
            dependencies=[Depends(require_permission("content:read"))])
async def get_item(item_id: int, session: AsyncSession = Depends(get_session)) -> ItemOut:
    item = (
        await session.execute(select(ContentItem).where(ContentItem.id == item_id))
    ).scalar_one_or_none()
    if item is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Content item not found")
    out = ItemOut.model_validate(item)
    if item.created_by is not None:
        # D-044: the preview expands the [[MWR]] token with the creator's
        # personal referral URL (a public business link — safe for
        # content:read holders).
        out.creator_mwr_ref_url = await session.scalar(
            select(User.mwr_ref_url).where(User.id == item.created_by)
        )
    return out


@router.post("/content/items", response_model=ItemOut, status_code=201,
             dependencies=[Depends(require_permission("content:manage"))])
async def create_item(
    payload: ItemIn,
    principal: Principal = Depends(get_principal),
    session: AsyncSession = Depends(get_session),
) -> ItemOut:
    item = ContentItem(**payload.model_dump(), created_by=_actor_id(principal))
    session.add(item)
    try:
        await session.commit()
    except IntegrityError as exc:
        await session.rollback()
        raise HTTPException(
            status.HTTP_409_CONFLICT, "external_url already ingested"
        ) from exc
    await session.refresh(item)
    return ItemOut.model_validate(item)


@router.delete("/content/items/{item_id}",
               dependencies=[Depends(require_permission("content:manage"))])
async def delete_content_item(
    item_id: int,
    session: AsyncSession = Depends(get_session),
) -> dict:
    """D-050: erase the material with everything the system keeps about
    it — publications in every status (delivered ones included),
    translations, media rows and files. The messages already delivered
    to Telegram stay in the channels."""
    deleted = await delete_content_item_everywhere(session, item_id)
    if deleted is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Content item not found")
    return {"deleted": item_id, "publication_ids": deleted}


@router.delete("/content/publications/{publication_id}",
               dependencies=[Depends(require_permission("content:publish"))])
async def delete_publication(
    publication_id: int,
    session: AsyncSession = Depends(get_session),
) -> dict:
    """D-050: erase the post — the material of the publication with every
    its publication (delivered ones included), translations, media rows
    and files. The messages already delivered to Telegram stay in the
    channels."""
    publication = (
        await session.execute(
            select(ContentPublication).where(
                ContentPublication.id == publication_id
            )
        )
    ).scalar_one_or_none()
    if publication is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Publication not found")
    item_id = publication.content_item_id
    deleted = await delete_content_item_everywhere(session, item_id)
    if deleted is None:  # unreachable through the FK — kept for safety
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Content item not found")
    return {"deleted": item_id, "publication_ids": deleted}


@router.get("/content/publications/{publication_id}",
            response_model=PublicationSingleOut,
            dependencies=[Depends(require_permission("content:read"))])
async def get_publication(
    publication_id: int,
    session: AsyncSession = Depends(get_session),
) -> PublicationSingleOut:
    """One publication with its CURRENT status (D-077): the Studio modal
    shows the buttons by this, not by the possibly stale list the page
    was rendered with — the bot poller may have delivered the post in
    between. ``pair_status`` is the status of the OTHER language's
    approved publication of the same material (D-077 pair delivery)."""
    publication = await session.get(ContentPublication, publication_id)
    if publication is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Publication not found")
    pair = await _other_language_pair(session, publication, approved_only=False)
    return PublicationSingleOut(
        **PublicationOut.model_validate(publication).model_dump(),
        pair_id=pair.id if pair is not None else None,
        pair_status=pair.status if pair is not None else None,
    )


async def _other_language_pair(
    session: AsyncSession,
    publication: ContentPublication,
    approved_only: bool,
) -> ContentPublication | None:
    """The newest publication of the same material for the OTHER
    language's channel (the RU post and its EN version, D-060/D-077)."""
    channel = await session.get(PublishingChannel, publication.channel_id)
    if channel is None:
        return None
    other_language = "en" if channel.language == "ru" else "ru"
    conditions = [
        ContentPublication.content_item_id == publication.content_item_id,
        ContentPublication.id != publication.id,
        PublishingChannel.language == other_language,
        PublishingChannel.is_active.is_(True),
        PublishingChannel.kind == "telegram",
    ]
    if approved_only:
        conditions.append(ContentPublication.status == "approved")
    return (
        await session.execute(
            select(ContentPublication)
            .join(PublishingChannel, PublishingChannel.id == ContentPublication.channel_id)
            .where(*conditions)
            .order_by(ContentPublication.id.desc())
            .limit(1)
        )
    ).scalar_one_or_none()


@router.post("/content/publications/{publication_id}/deliver",
             dependencies=[Depends(require_permission("content:publish"))])
async def deliver_publication_immediately(
    publication_id: int,
    pair: bool = False,
    session: AsyncSession = Depends(get_session),
    session_factory=Depends(get_session_factory),
) -> dict:
    """Deliver ONE approved publication to Telegram right now (owner
    request), bypassing the bot outbox poll. Requires BOT_TOKEN; the
    publication must be in status approved (a failed post is deleted and
    created anew, D-050). The
    response carries the row's REAL status: a row whose text no longer
    matches the approved snapshot is `blocked` at delivery (D-048).
    D-077: with ``pair=true`` the OTHER language's approved publication
    of the same material is delivered too (one click for RU and EN —
    mirrors the pair approval); a missing or non-approved pair does not
    fail the request — only this row is delivered."""
    publication = (
        await session.execute(
            select(ContentPublication).where(
                ContentPublication.id == publication_id
            )
        )
    ).scalar_one_or_none()
    if publication is None or publication.status != "approved":
        raise HTTPException(
            status.HTTP_404_NOT_FOUND,
            "Approved publication not found",
        )
    pair_row = (
        await _other_language_pair(session, publication, approved_only=True)
        if pair
        else None
    )
    settings = get_settings()
    try:
        outcome = await deliver_publication_now(
            publication_id, session_factory, settings.bot_token
        )
    except RuntimeError as exc:
        raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, str(exc)) from exc
    # D-077 (review): a pair-delivery error must not fail the whole
    # response — the main row is already delivered by this point; the
    # pair's real status is refreshed and the error is reported in `pair`.
    pair_payload = None
    if pair_row is not None:
        pair_outcome = None
        pair_error = None
        try:
            pair_outcome = await deliver_publication_now(
                pair_row.id, session_factory, settings.bot_token
            )
        except Exception as exc:  # noqa: BLE001 — reported, not raised
            pair_error = str(exc)[:255]
        await session.refresh(pair_row)
        pair_payload = {
            "id": pair_row.id,
            "status": pair_row.status,
            "outcome": pair_outcome,
            "error": pair_error,
        }
    await session.refresh(publication)
    return {
        "outcome": outcome,
        "status": publication.status,
        "pair": pair_payload,
    }


@router.post("/content/generate",
             dependencies=[Depends(require_permission("content:manage"))])
async def generate_post_text(
    payload: AiGenerateIn,
    principal: Principal = Depends(get_principal),
    session: AsyncSession = Depends(get_session),
) -> dict:
    """Generate a Telegram post draft from a free-form prompt (Z.ai GLM).
    Compliance rules are embedded in the adapter system prompt; the result
    is NOT saved — it lands in the Studio form for human editing."""
    try:
        result = await get_llm_adapter().generate(
            payload.prompt, payload.language
        )
    except LLMDisabledError as exc:
        raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, str(exc)) from exc
    except LLMConfigError as exc:
        raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, str(exc)) from exc
    except LLMError as exc:
        raise HTTPException(status.HTTP_502_BAD_GATEWAY, str(exc)) from exc
    session.add(
        AiResult(
            task_type="generation",
            user_id=_actor_id(principal),
            input_text=payload.prompt[:1000],
            output_json=json.dumps(
                {
                    "language": payload.language,
                    "tokens": result["tokens"],
                    "title": result["title"][:120],
                    "text": result["text"][:120],
                },
                ensure_ascii=False,
            )[:500],
            model=result["model"],
            confidence=0.0,
            duration_ms=result["duration_ms"],
        )
    )
    await session.commit()
    return {
        "title": result["title"],
        "text": result["text"],
        "model": result["model"],
        "tokens": result["tokens"],
    }


@router.get("/content/media/{media_id}/file",
            dependencies=[Depends(require_permission("content:read"))])
async def get_media_file(media_id: int, session: AsyncSession = Depends(get_session)):
    """Serve the stored media file (Telegram post preview in the Studio)."""
    from app.models.content import MediaAsset

    asset = (
        await session.execute(
            select(MediaAsset).where(MediaAsset.id == media_id)
        )
    ).scalar_one_or_none()
    if asset is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Media asset not found")
    try:
        path = resolve_media_path(asset.file_key)
    except ValueError as exc:
        raise HTTPException(status.HTTP_404_NOT_FOUND, str(exc)) from exc
    if not path.is_file():
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Media file missing")
    media_types = {".jpg": "image/jpeg", ".jpeg": "image/jpeg",
                   ".png": "image/png", ".webp": "image/webp"}
    return FileResponse(
        path, media_type=media_types.get(path.suffix.lower(), "application/octet-stream")
    )


@router.post("/content/items/{item_id}/translations/ai-draft",
             response_model=TranslationOut,
             dependencies=[Depends(require_permission("content:manage"))])
async def ai_draft_translation_endpoint(
    item_id: int,
    payload: AiDraftIn,
    principal: Principal = Depends(get_principal),
    session: AsyncSession = Depends(get_session),
) -> TranslationOut:
    """AI draft of a publication translation (MVP-017 Этап 2): LLM drafts
    title+body, the fact check (ТЗ §7.2-12) rejects lost numbers, the
    result is stored as a DRAFT for human review."""
    item = (
        await session.execute(select(ContentItem).where(ContentItem.id == item_id))
    ).scalar_one_or_none()
    if item is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Content item not found")
    adapter = get_llm_adapter()
    try:
        translation = await ai_draft_translation(
            session,
            adapter,
            item,
            payload.target_language,
            _actor_id(principal),
        )
    except ValueError as exc:
        await session.rollback()
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, str(exc)) from exc
    except LLMDisabledError as exc:
        raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, str(exc)) from exc
    except LLMConfigError as exc:
        raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, str(exc)) from exc
    except LLMError as exc:
        raise HTTPException(status.HTTP_502_BAD_GATEWAY, str(exc)) from exc
    return TranslationOut.model_validate(translation)


@router.get("/content/ai-journal", response_model=list[dict],
            dependencies=[Depends(require_permission("content:read"))])
async def ai_journal(
    session: AsyncSession = Depends(get_session),
) -> list[dict]:
    """Last 50 LLM operations (translation/generation) with token usage —
    the AI-генерация page cost table."""
    rows = await session.execute(
        select(AiResult)
        .where(AiResult.task_type.in_(["translation", "generation"]))
        .order_by(AiResult.id.desc())
        .limit(50)
    )
    out = []
    for r in rows.scalars().all():
        meta: dict = {}
        try:
            meta = json.loads(r.output_json) if r.output_json else {}
        except json.JSONDecodeError:
            pass
        out.append(
            {
                "id": r.id,
                "created_at": r.created_at.isoformat() if r.created_at else None,
                "task_type": r.task_type,
                "language": meta.get("language"),
                "model": r.model,
                "tokens": meta.get("tokens"),
                "excerpt": (r.input_text or "")[:80],
            }
        )
    return out


@router.get("/content/translations", response_model=TranslationListOut,
            dependencies=[Depends(require_permission("content:read"))])
async def list_all_translations(
    session: AsyncSession = Depends(get_session),
) -> TranslationListOut:
    """All translations across materials (AI Translations page)."""
    rows = await session.execute(
        select(ContentTranslation, ContentItem.title)
        .join(ContentItem, ContentItem.id == ContentTranslation.content_item_id)
        .order_by(ContentTranslation.updated_at.desc())
    )
    items = [
        {
            **TranslationOut.model_validate(t).model_dump(),
            "item_title": title,
        }
        for t, title in rows.all()
    ]
    return TranslationListOut(total=len(items), items=items)


@router.post("/content/items/{item_id}/classify", response_model=ClassifyOut,
             dependencies=[Depends(require_permission("content:manage"))])
async def classify_item(
    item_id: int,
    session: AsyncSession = Depends(get_session),
) -> ClassifyOut:
    item = (
        await session.execute(select(ContentItem).where(ContentItem.id == item_id))
    ).scalar_one_or_none()
    if item is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Content item not found")
    topic, audience = classify_content(session, item)
    if topic is not None:
        item.topic = topic
        item.audience = audience
    item.status = "classified"
    await session.commit()
    await session.refresh(item)
    return ClassifyOut(topic=item.topic, audience=item.audience, status=item.status)


# --- Translations ---


@router.get("/content/items/{item_id}/translations", response_model=list[TranslationOut],
            dependencies=[Depends(require_permission("content:read"))])
async def list_translations(
    item_id: int, session: AsyncSession = Depends(get_session)
) -> list[TranslationOut]:
    rows = await session.execute(
        select(ContentTranslation)
        .where(ContentTranslation.content_item_id == item_id)
        .order_by(ContentTranslation.language)
    )
    return [TranslationOut.model_validate(r) for r in rows.scalars().all()]


@router.post("/content/items/{item_id}/translations", response_model=TranslationOut,
             status_code=201, dependencies=[Depends(require_permission("content:manage"))])
async def upsert_item_translation(
    item_id: int,
    payload: TranslationIn,
    principal: Principal = Depends(get_principal),
    session: AsyncSession = Depends(get_session),
) -> TranslationOut:
    item = (
        await session.execute(select(ContentItem).where(ContentItem.id == item_id))
    ).scalar_one_or_none()
    if item is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Content item not found")
    try:
        row = await upsert_translation(
            session,
            item_id,
            payload.language,
            payload.title,
            payload.body_text,
            _actor_id(principal),
        )
    except StaleDataError as exc:
        # The material (or its translation) was deleted while this request
        # was running (D-050): the update matched no row.
        await session.rollback()
        raise HTTPException(
            status.HTTP_404_NOT_FOUND, "Content item not found"
        ) from exc
    except IntegrityError as exc:
        await session.rollback()
        raise HTTPException(
            status.HTTP_409_CONFLICT, "Translation already exists"
        ) from exc
    except ValueError as exc:
        raise _value_error_422(exc) from exc
    return TranslationOut.model_validate(row)


# --- Media assets (rights registry) ---


@router.get("/media/assets", response_model=list[MediaOut],
            dependencies=[Depends(require_permission("content:read"))])
async def list_media(
    session: AsyncSession = Depends(get_session),
    content_item_id: int | None = None,
) -> list[MediaOut]:
    filters = []
    if content_item_id:
        filters.append(MediaAsset.content_item_id == content_item_id)
    rows = await session.execute(
        select(MediaAsset).where(*filters).order_by(MediaAsset.id)
    )
    return [MediaOut.model_validate(r) for r in rows.scalars().all()]


@router.post("/content/items/{item_id}/media", response_model=MediaOut, status_code=201,
             dependencies=[Depends(require_permission("content:manage"))])
async def add_media(
    item_id: int,
    payload: MediaIn,
    principal: Principal = Depends(get_principal),
    session: AsyncSession = Depends(get_session),
) -> MediaOut:
    item = (
        await session.execute(select(ContentItem).where(ContentItem.id == item_id))
    ).scalar_one_or_none()
    if item is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Content item not found")
    asset = MediaAsset(
        content_item_id=item_id,
        **payload.model_dump(),
        created_by=_actor_id(principal),
    )
    session.add(asset)
    await session.commit()
    await session.refresh(asset)
    return MediaOut.model_validate(asset)


@router.patch("/media/{media_id}", response_model=MediaOut,
              dependencies=[Depends(require_permission("content:manage"))])
async def patch_media(
    media_id: int,
    payload: MediaPatch,
    session: AsyncSession = Depends(get_session),
) -> MediaOut:
    asset = (
        await session.execute(select(MediaAsset).where(MediaAsset.id == media_id))
    ).scalar_one_or_none()
    if asset is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Media asset not found")
    changes = payload.model_dump(exclude_unset=True)
    for key, value in changes.items():
        setattr(asset, key, value)
    await session.commit()
    await session.refresh(asset)
    return MediaOut.model_validate(asset)


# --- Channels ---


@router.get("/content/channels", response_model=list[ChannelOut],
            dependencies=[Depends(require_permission("content:read"))])
async def list_channels(session: AsyncSession = Depends(get_session)) -> list[ChannelOut]:
    rows = await session.execute(
        select(PublishingChannel).order_by(PublishingChannel.id)
    )
    return [ChannelOut.model_validate(r) for r in rows.scalars().all()]


@router.patch("/content/channels/{channel_id}", response_model=ChannelOut,
              dependencies=[Depends(require_permission("content:manage"))])
async def patch_channel_window(
    channel_id: int,
    payload: ChannelWindowPatch,
    session: AsyncSession = Depends(get_session),
) -> ChannelOut:
    """Set the daily delivery window for a channel (MVP-016, UTC; both
    bounds together — validated in the schema)."""
    channel = (
        await session.execute(
            select(PublishingChannel).where(PublishingChannel.id == channel_id)
        )
    ).scalar_one_or_none()
    if channel is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Channel not found")
    channel.publish_from = payload.publish_from
    channel.publish_to = payload.publish_to
    await session.commit()
    await session.refresh(channel)
    return ChannelOut.model_validate(channel)


@router.post("/content/channels", response_model=ChannelOut, status_code=201,
             dependencies=[Depends(require_permission("content:manage"))])
async def create_channel(
    payload: ChannelIn,
    principal: Principal = Depends(get_principal),
    session: AsyncSession = Depends(get_session),
) -> ChannelOut:
    channel = PublishingChannel(
        **payload.model_dump(), created_by=_actor_id(principal)
    )
    session.add(channel)
    try:
        await session.commit()
    except IntegrityError as exc:
        await session.rollback()
        raise HTTPException(status.HTTP_409_CONFLICT, "Channel code already exists") from exc
    await session.refresh(channel)
    return ChannelOut.model_validate(channel)


# --- Publications (gates + 3 modes) ---


@router.post("/content/publications", response_model=PublicationOut, status_code=201,
             dependencies=[Depends(require_permission("content:publish"))])
async def create_publication(
    payload: PublicationIn,
    principal: Principal = Depends(get_principal),
    session: AsyncSession = Depends(get_session),
) -> PublicationOut:
    try:
        publication = await request_publication(
            session,
            payload.content_item_id,
            payload.translation_id,
            payload.channel_id,
            payload.mode,
            _actor_id(principal),
            cta_text=payload.cta_text,
        )
    except ValueError as exc:
        raise _value_error_422(exc) from exc
    except IntegrityError as exc:
        # The material was deleted while this request was running (D-050).
        await session.rollback()
        raise _value_error_422(
            ValueError("Content item not found")
        ) from exc
    return PublicationOut.model_validate(publication)


_NOT_PENDING = object()  # list marker: the row is not pending (not re-checked)


@router.get("/content/publications", response_model=PublicationListOut,
            dependencies=[Depends(require_permission("content:read"))])
async def list_publications(
    session: AsyncSession = Depends(get_session),
    publication_status: str | None = Query(None, alias="status"),
    limit: int = Query(50, ge=1, le=200),
    offset: int = Query(0, ge=0),
) -> PublicationListOut:
    filters = []
    if publication_status:
        filters.append(ContentPublication.status == publication_status)
    total = await session.scalar(
        select(func.count()).select_from(ContentPublication).where(*filters)
    )
    rows = await session.execute(
        select(ContentPublication)
        .where(*filters)
        .order_by(ContentPublication.id.desc())
        .limit(limit)
        .offset(offset)
    )
    publications = rows.scalars().all()
    # CTA returns (D-035 Этап C): TouchEvents through the campaign share link.
    link_ids = {p.cta_share_link_id for p in publications if p.cta_share_link_id}
    returns: dict[int, int] = {}
    if link_ids:
        from app.models.marketing import TouchEvent

        counts = await session.execute(
            select(TouchEvent.share_link_id, func.count())
            .where(TouchEvent.share_link_id.in_(link_ids))
            .group_by(TouchEvent.share_link_id)
        )
        returns = {lid: cnt for lid, cnt in counts.all()}
    # D-049: a pending post that the approval will refuse is reported here
    # too, so Studio can mark it before the click. The caption reason is
    # re-checked now (the photo set and the [[MWR]] count may differ from
    # the request time) and replaces its request-time wording in the
    # response; the stored row is not touched.
    problems = await pending_delivery_problems(session, publications)
    items = []
    for r in publications:
        out = PublicationOut.model_validate(r)
        code = problems.get(r.id, _NOT_PENDING)
        if code is not _NOT_PENDING:
            parts = [
                part.strip()
                for part in (out.blocked_reason or "").split(";")
                if part.strip()
                and "attribution beyond photo caption limit" not in part
            ]
            if code is not None and code not in parts:
                parts.append(code)
            out.blocked_reason = "; ".join(parts) or None
        if r.cta_share_link_id is not None:
            out.cta_returns = returns.get(r.cta_share_link_id, 0)
        items.append(out)
    return PublicationListOut(total=total or 0, items=items)


@router.post("/content/publications/{publication_id}/approve-pair",
             dependencies=[Depends(require_permission("content:publish"))])
async def approve_publication_pair(
    publication_id: int,
    principal: Principal = Depends(get_principal),
    session: AsyncSession = Depends(get_session),
) -> dict:
    """D-060: approve this publication together with the pending
    publication of the same material for the other language's channel
    (the Russian post and its English version) — all or nothing."""
    publication = await session.get(ContentPublication, publication_id)
    if publication is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Publication not found")
    channel = await session.get(PublishingChannel, publication.channel_id)
    others = (
        await session.execute(
            select(ContentPublication.id)
            .join(
                PublishingChannel,
                PublishingChannel.id == ContentPublication.channel_id,
            )
            .where(
                ContentPublication.content_item_id == publication.content_item_id,
                ContentPublication.status == "pending",
                ContentPublication.id != publication.id,
                # The pair is the ENGLISH version: the channel of the other
                # language, carrying a translation (never the RU text).
                PublishingChannel.language == "en",
                PublishingChannel.is_active.is_(True),
                ContentPublication.translation_id.is_not(None),
            )
            .limit(1)
        )
    ).scalars().all()
    try:
        rows = await approve_publications_together(
            session, [publication.id, *others], _actor_id(principal)
        )
    except ValueError as exc:
        await session.rollback()
        raise _value_error_422(exc) from exc
    if rows is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Publication not found")
    return {"approved": [row.id for row in rows]}


@router.post("/content/publications/{publication_id}/approve",
             response_model=PublicationOut,
             dependencies=[Depends(require_permission("content:publish"))])
async def approve_publication(
    publication_id: int,
    auto_translate: bool = True,
    principal: Principal = Depends(get_principal),
    session: AsyncSession = Depends(get_session),
) -> PublicationOut:
    try:
        publication = await set_publication_status(
            session, publication_id, "approved", _actor_id(principal)
        )
    except ValueError as exc:
        # D-049: a post whose attribution does not fit under its photo is
        # refused at approval with an explanation (it could never deliver).
        raise _value_error_422(exc) from exc
    if publication is None:
        raise HTTPException(
            status.HTTP_404_NOT_FOUND, "Pending publication not found"
        )
    # MVP-017 stage 3 (variant B): auto-draft the second language of the
    # pair on approval. Never blocks the approval: any failure is
    # journalled into ai_results and surfaced on /ai-analytics.
    if get_settings().llm_enabled and auto_translate:
        item = await session.get(ContentItem, publication.content_item_id)
        try:
            outcome = await auto_draft_second_language(
                session,
                get_llm_adapter(),
                publication,
                item,
                _actor_id(principal),
            )
        except Exception as exc:  # noqa: BLE001 — переводы не блокируют одобрение
            await session.rollback()
            outcome = f"error: {exc}"
            session.add(
                AiResult(
                    task_type="translation",
                    user_id=_actor_id(principal),
                    input_text=(item.title if item else "")[:1000],
                    output_json=json.dumps({"trigger": "auto-on-approval", "error": str(exc)[:300]}, ensure_ascii=False)[:500],
                    model="llm-error",
                    confidence=0.0,
                )
            )
            await session.commit()
    return PublicationOut.model_validate(publication)


@router.post("/content/publications/{publication_id}/reject",
             response_model=PublicationOut,
             dependencies=[Depends(require_permission("content:publish"))])
async def reject_publication(
    publication_id: int,
    principal: Principal = Depends(get_principal),
    session: AsyncSession = Depends(get_session),
) -> PublicationOut:
    publication = await set_publication_status(
        session, publication_id, "rejected", _actor_id(principal)
    )
    if publication is None:
        raise HTTPException(
            status.HTTP_404_NOT_FOUND, "Pending publication not found"
        )
    return PublicationOut.model_validate(publication)


@router.post(
    "/content/publications/{publication_id}/resend",
    response_model=PublicationOut,
    dependencies=[Depends(require_permission("content:publish"))],
)
async def resend_publication_endpoint(
    publication_id: int,
    principal: Principal = Depends(get_principal),
    session: AsyncSession = Depends(get_session),
) -> PublicationOut:
    """Resend a delivered (published) post to its channel without changes
    (D-045): a new append-only publication row (approved) is created for
    the same item/translation/channel with the same CTA link and
    approved-text snapshot; the CURRENT text must still match that
    snapshot — edited after approval → 422 (D-048; rows without a
    snapshot fall back to the hard gates, D-047)."""
    try:
        clone = await resend_publication(
            session, publication_id, _actor_id(principal)
        )
    except ValueError as exc:
        raise _value_error_422(exc) from exc
    if clone is None:
        raise HTTPException(
            status.HTTP_404_NOT_FOUND, "Publication not found"
        )
    return PublicationOut.model_validate(clone)


@router.get("/content/expenses", response_model=list[ExpenseOut],
            dependencies=[Depends(require_permission("content:read"))])
async def list_expenses(
    session: AsyncSession = Depends(get_session),
    share_link_id: int | None = None,
) -> list[ExpenseOut]:
    filters = []
    if share_link_id:
        filters.append(CampaignExpense.share_link_id == share_link_id)
    rows = await session.execute(
        select(CampaignExpense)
        .where(*filters)
        .order_by(CampaignExpense.expense_date, CampaignExpense.id)
    )
    return [ExpenseOut.model_validate(r) for r in rows.scalars().all()]


@router.post("/content/expenses", response_model=ExpenseOut, status_code=201,
             dependencies=[Depends(require_permission("content:manage"))])
async def create_expense(
    payload: ExpenseIn,
    principal: Principal = Depends(get_principal),
    session: AsyncSession = Depends(get_session),
) -> ExpenseOut:
    link = (
        await session.execute(
            select(ShareLink).where(ShareLink.id == payload.share_link_id)
        )
    ).scalar_one_or_none()
    if link is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Share link not found")
    expense = CampaignExpense(
        share_link_id=payload.share_link_id,
        amount=payload.amount,
        currency=payload.currency,
        expense_date=payload.expense_date,
        note=payload.note,
        created_by=_actor_id(principal),
    )
    session.add(expense)
    await session.commit()
    await session.refresh(expense)
    return ExpenseOut.model_validate(expense)


# --- Post scheduler organizer tasks (D-033/D-034) ---------------------------
#
# Assignment rules (D-034, owner request 02.12.2026; self-assignment
# explicitly confirmed by the owner):
#   * service principal / content:manage — assign to anyone (a user and/or
#     a role);
#   * teams:manage (team manager) — only to users of the managed teams, no
#     role assignment;
#   * everyone else — self-assignment (and personal tasks without an
#     assignee, visible to the creator only).
# Visibility of the list: content:read → all tasks; otherwise tasks
# assigned to me / my roles / created by me; team manager — tasks of the
# managed teams. The assignee may toggle is_done on tasks assigned to
# them; texts, dates and assignees change only per the rules above.


def _is_service_principal(principal: Principal) -> bool:
    return isinstance(principal, ServicePrincipal)


async def _ensure_scheduler_channel(session: AsyncSession, channel_id: int) -> None:
    channel = (
        await session.execute(
            select(PublishingChannel).where(PublishingChannel.id == channel_id)
        )
    ).scalar_one_or_none()
    if channel is None:
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail=f"Unknown channel id: {channel_id}",
        )


async def _ensure_scheduler_assignees(
    session: AsyncSession,
    assignee_user_id: int | None,
    assignee_role_code: str | None,
) -> None:
    """The assignee user and role must exist (422 otherwise)."""
    if assignee_user_id is not None:
        user = (
            await session.execute(select(User).where(User.id == assignee_user_id))
        ).scalar_one_or_none()
        if user is None:
            raise HTTPException(
                status.HTTP_422_UNPROCESSABLE_CONTENT,
                detail=f"Unknown assignee user id: {assignee_user_id}",
            )
    if assignee_role_code is not None:
        role = (
            await session.execute(
                select(Role).where(Role.code == assignee_role_code)
            )
        ).scalar_one_or_none()
        if role is None:
            raise HTTPException(
                status.HTTP_422_UNPROCESSABLE_CONTENT,
                detail=f"Unknown assignee role code: {assignee_role_code}",
            )


def _can_manage_tasks(principal: Principal) -> bool:
    """Service principal or content:manage (owner / content_manager)."""
    return _is_service_principal(principal) or (
        "content:manage" in user_permissions(principal)
    )


async def _ensure_task_create_allowed(
    principal: Principal,
    session: AsyncSession,
    payload: SchedulerTaskIn,
) -> None:
    """Assignment rules for a new task (D-034); raises 403 otherwise."""
    if _can_manage_tasks(principal):
        return
    perms = user_permissions(principal)
    if payload.assignee_role_code is not None:
        raise HTTPException(
            status.HTTP_403_FORBIDDEN,
            detail="Назначать задачи на роль может только владелец",
        )
    if payload.assignee_user_id is None or payload.assignee_user_id == principal.user.id:
        return  # self-assignment / personal task
    if "teams:manage" in perms:
        team_users = await managed_team_user_ids(
            session, await managed_team_ids(session, principal.user.id)
        )
        if payload.assignee_user_id in team_users:
            return
        raise HTTPException(
            status.HTTP_403_FORBIDDEN,
            detail="Можно поручать задачи только участникам ваших команд",
        )
    raise HTTPException(
        status.HTTP_403_FORBIDDEN,
        detail="Назначать задачи другим пользователям может владелец; себе — можно",
    )


async def _ensure_task_patch_allowed(
    principal: Principal,
    session: AsyncSession,
    row: SchedulerTask,
    payload: SchedulerTaskPatch,
) -> None:
    """Edit rules for an existing task (D-034); raises 403 otherwise."""
    if _can_manage_tasks(principal):
        return
    perms = user_permissions(principal)
    is_creator = row.created_by == principal.user.id
    my_roles = user_role_codes(principal)
    is_assignee = row.assignee_user_id == principal.user.id or (
        row.assignee_role_code is not None and row.assignee_role_code in my_roles
    )
    is_tm = "teams:manage" in perms
    if not (is_creator or is_assignee or is_tm):
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Нет доступа к этой задаче")
    if is_tm:
        # Scope first (QA gate D-034): a team manager may touch only tasks
        # he created or that are assigned to users of the managed teams —
        # PATCH is id-addressed, the list scope does not protect it. A task
        # assigned to the TM himself stays accessible (the assignee may
        # always toggle done).
        team_users = await managed_team_user_ids(
            session, await managed_team_ids(session, principal.user.id)
        )
        in_scope = (
            row.created_by == principal.user.id
            or row.assignee_user_id == principal.user.id
            or (
                row.assignee_user_id is not None
                and row.assignee_user_id in team_users
            )
        )
        if not in_scope:
            raise HTTPException(
                status.HTTP_403_FORBIDDEN,
                detail="Можно изменять только задачи вашей команды",
            )
    assignee_change = (
        "assignee_user_id" in payload.model_fields_set
        and payload.assignee_user_id != row.assignee_user_id
    ) or (
        "assignee_role_code" in payload.model_fields_set
        and payload.assignee_role_code != row.assignee_role_code
    )
    if is_tm:
        if assignee_change and payload.assignee_role_code is not None:
            raise HTTPException(
                status.HTTP_403_FORBIDDEN,
                detail="Назначать задачи на роль может только владелец",
            )
        if (
            "assignee_user_id" in payload.model_fields_set
            and payload.assignee_user_id is not None
            and payload.assignee_user_id not in team_users
        ):
            raise HTTPException(
                status.HTTP_403_FORBIDDEN,
                detail="Можно поручать задачи только участникам ваших команд",
            )
        return
    if is_creator:
        if assignee_change:
            raise HTTPException(
                status.HTTP_403_FORBIDDEN,
                detail="Изменять исполнителя может владелец или руководитель команды",
            )
        return
    if is_assignee:
        # The assignee may only toggle is_done on the task.
        if any(
            f in payload.model_fields_set
            for f in (
                "title",
                "task_date",
                "task_time",
                "note",
                "channel_id",
                "assignee_user_id",
                "assignee_role_code",
            )
        ):
            raise HTTPException(
                status.HTTP_403_FORBIDDEN,
                detail="Исполнителю доступна только отметка выполнения",
            )
        return
    raise HTTPException(status.HTTP_403_FORBIDDEN, "Нет доступа к этой задаче")


async def _ensure_task_delete_allowed(
    principal: Principal, row: SchedulerTask
) -> None:
    """Delete: service principal / content:manage / the task creator."""
    if _can_manage_tasks(principal):
        return
    if not _is_service_principal(principal) and row.created_by == principal.user.id:
        return
    raise HTTPException(
        status.HTTP_403_FORBIDDEN,
        detail="Удалить задачу может её автор или владелец",
    )


async def _scheduler_task_out(
    session: AsyncSession, row: SchedulerTask
) -> SchedulerTaskOut:
    """Response with the resolved assignee display names."""
    user_name = None
    if row.assignee_user_id is not None:
        user = (
            await session.execute(
                select(User).where(User.id == row.assignee_user_id)
            )
        ).scalar_one_or_none()
        user_name = (user.display_name or user.email) if user else None
    role_name = None
    if row.assignee_role_code is not None:
        role = (
            await session.execute(
                select(Role).where(Role.code == row.assignee_role_code)
            )
        ).scalar_one_or_none()
        role_name = (role.name_ru or role.code) if role else None
    return SchedulerTaskOut(
        id=row.id,
        title=row.title,
        note=row.note,
        task_date=row.task_date,
        task_time=row.task_time,
        channel_id=row.channel_id,
        is_done=row.is_done,
        created_at=row.created_at,
        created_by=row.created_by,
        assignee_user_id=row.assignee_user_id,
        assignee_role_code=row.assignee_role_code,
        assignee_user_name=user_name,
        assignee_role_name=role_name,
    )


@router.get("/content/scheduler/tasks",
            response_model=list[SchedulerTaskOut],
            dependencies=[Depends(get_principal)])
async def list_scheduler_tasks(
    principal: Principal = Depends(get_principal),
    session: AsyncSession = Depends(get_session),
    date_from: date | None = Query(None, alias="from"),
    date_to: date | None = Query(None, alias="to"),
) -> list[SchedulerTaskOut]:
    """Organizer tasks of the post scheduler, optionally limited to a date
    range (the calendar asks for its visible grid span).

    Visibility (D-034): content:read — all tasks; otherwise tasks assigned
    to the principal (directly or via a role), created by the principal,
    or — for a team manager — assigned to users of the managed teams."""
    filters = []
    if date_from is not None:
        filters.append(SchedulerTask.task_date >= date_from)
    if date_to is not None:
        filters.append(SchedulerTask.task_date <= date_to)
    if not _can_manage_tasks(principal) and (
        "content:read" not in user_permissions(principal)
    ):
        conditions = [
            SchedulerTask.assignee_user_id == principal.user.id,
            SchedulerTask.created_by == principal.user.id,
        ]
        my_roles = user_role_codes(principal)
        if my_roles:
            conditions.append(SchedulerTask.assignee_role_code.in_(my_roles))
        if "teams:manage" in user_permissions(principal):
            team_users = await managed_team_user_ids(
                session, await managed_team_ids(session, principal.user.id)
            )
            if team_users:
                conditions.append(SchedulerTask.assignee_user_id.in_(team_users))
        filters.append(or_(*conditions))
    rows = (
        await session.execute(
            select(SchedulerTask)
            .where(*filters)
            # D-065: inside a day — by time (system tasks without a
            # time come first), then by creation order.
            .order_by(SchedulerTask.task_date, SchedulerTask.task_time, SchedulerTask.id)
        )
    ).scalars().all()
    return [await _scheduler_task_out(session, r) for r in rows]


@router.get("/content/scheduler/tasks/summary",
            response_model=SchedulerSummaryOut,
            dependencies=[Depends(get_principal)])
async def scheduler_tasks_summary(
    principal: Principal = Depends(get_principal),
    session: AsyncSession = Depends(get_session),
) -> SchedulerSummaryOut:
    """Dashboard counters (D-034): my open tasks (due today / overdue /
    until the end of the current week, Sunday inclusive) and the open tasks
    of the subordinates.

    «Мои» — tasks assigned to me directly or via one of my roles.
    «Подчиненные» — per D-034: content:manage (owner / content_manager) —
    ALL other users (everything the principal delegated); team_manager —
    members of the managed teams; users without those rights have no
    subordinates. Counted on the server (invariant 9)."""
    today = date.today()
    my_roles = user_role_codes(principal)
    sub_ids: set[int] = set()
    if _can_manage_tasks(principal):
        # The owner / content manager delegated to anyone: every other user
        # counts as a subordinate (owner request 02.12.2026 — a task assigned
        # to a user outside any team must still be counted).
        sub_ids = set(
            await session.scalars(
                select(User.id).where(User.id != principal.user.id)
            )
        )
    elif not _is_service_principal(principal):
        sub_ids = await managed_team_user_ids(
            session, await managed_team_ids(session, principal.user.id)
        )
        sub_ids.discard(principal.user.id)

    base = select(SchedulerTask).where(SchedulerTask.is_done.is_(False))
    if not _can_manage_tasks(principal) and (
        "content:read" not in user_permissions(principal)
    ):
        conditions = [SchedulerTask.assignee_user_id == principal.user.id]
        if my_roles:
            conditions.append(SchedulerTask.assignee_role_code.in_(my_roles))
        conditions.append(SchedulerTask.created_by == principal.user.id)
        base = base.where(or_(*conditions))

    rows = (await session.execute(base)).scalars().all()
    # End of the current week, Sunday inclusive (Monday-first week; if today
    # is Sunday the window is just today).
    week_end = today + timedelta(days=(6 - today.weekday()) % 7)
    today_mine = overdue_mine = week_mine = 0
    today_sub = overdue_sub = week_sub = 0
    for row in rows:
        is_mine = row.assignee_user_id == principal.user.id or (
            row.assignee_role_code is not None
            and row.assignee_role_code in my_roles
        )
        is_sub = row.assignee_user_id is not None and row.assignee_user_id in sub_ids
        if is_mine:
            if row.task_date == today:
                today_mine += 1
            elif row.task_date < today:
                overdue_mine += 1
            if today <= row.task_date <= week_end:
                week_mine += 1
        if is_sub:
            if row.task_date == today:
                today_sub += 1
            elif row.task_date < today:
                overdue_sub += 1
            if today <= row.task_date <= week_end:
                week_sub += 1
    return SchedulerSummaryOut(
        today_mine=today_mine,
        overdue_mine=overdue_mine,
        week_mine=week_mine,
        today_subordinates=today_sub,
        overdue_subordinates=overdue_sub,
        week_subordinates=week_sub,
        has_subordinates=bool(sub_ids),
    )


@router.post("/content/scheduler/tasks",
             response_model=SchedulerTaskOut,
             status_code=status.HTTP_201_CREATED,
             dependencies=[Depends(get_principal)])
async def create_scheduler_task(
    payload: SchedulerTaskIn,
    principal: Principal = Depends(get_principal),
    session: AsyncSession = Depends(get_session),
) -> SchedulerTaskOut:
    """Add an organizer task (title + date + time, optional note, channel and
    assignees per the D-034 rules — including self-assignment)."""
    # Assignment rules first (QA gate D-034): the existence checks below
    # must not leak channel/user ids to unauthorized callers.
    await _ensure_task_create_allowed(principal, session, payload)
    if payload.channel_id is not None:
        await _ensure_scheduler_channel(session, payload.channel_id)
    await _ensure_scheduler_assignees(
        session, payload.assignee_user_id, payload.assignee_role_code
    )
    row = SchedulerTask(
        title=payload.title,
        note=payload.note,
        task_date=payload.task_date,
        task_time=payload.task_time,
        channel_id=payload.channel_id,
        assignee_user_id=payload.assignee_user_id,
        assignee_role_code=payload.assignee_role_code,
        created_by=_actor_id(principal),
    )
    session.add(row)
    await session.commit()
    await session.refresh(row)
    return await _scheduler_task_out(session, row)


@router.patch("/content/scheduler/tasks/{task_id}",
              response_model=SchedulerTaskOut,
              dependencies=[Depends(get_principal)])
async def patch_scheduler_task(
    task_id: int,
    payload: SchedulerTaskPatch,
    principal: Principal = Depends(get_principal),
    session: AsyncSession = Depends(get_session),
) -> SchedulerTaskOut:
    """Partial update with the D-034 assignment rules: content:manage —
    everything; the creator — their own task (assignees unchanged); the
    team manager — tasks within the team scope; the assignee — only the
    done toggle."""
    row = (
        await session.execute(
            select(SchedulerTask).where(SchedulerTask.id == task_id)
        )
    ).scalar_one_or_none()
    if row is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Task not found")
    await _ensure_task_patch_allowed(principal, session, row, payload)
    # Distinguish "field absent" from "field explicitly null" so the edit
    # form can clear the optional links (note uses "" as its marker).
    if "channel_id" in payload.model_fields_set and payload.channel_id is not None:
        await _ensure_scheduler_channel(session, payload.channel_id)
    if (
        "assignee_user_id" in payload.model_fields_set
        or "assignee_role_code" in payload.model_fields_set
    ):
        await _ensure_scheduler_assignees(
            session,
            payload.assignee_user_id
            if "assignee_user_id" in payload.model_fields_set
            else row.assignee_user_id,
            payload.assignee_role_code
            if "assignee_role_code" in payload.model_fields_set
            else row.assignee_role_code,
        )
    if payload.title is not None:
        row.title = payload.title
    if payload.task_date is not None:
        row.task_date = payload.task_date
    if payload.task_time is not None:
        row.task_time = payload.task_time
    if payload.note is not None:
        row.note = payload.note or None
    if "channel_id" in payload.model_fields_set:
        row.channel_id = payload.channel_id
    if "assignee_user_id" in payload.model_fields_set:
        row.assignee_user_id = payload.assignee_user_id
    if "assignee_role_code" in payload.model_fields_set:
        row.assignee_role_code = payload.assignee_role_code
    if payload.is_done is not None:
        row.is_done = payload.is_done
    await session.commit()
    await session.refresh(row)
    return await _scheduler_task_out(session, row)


@router.delete("/content/scheduler/tasks/{task_id}",
               dependencies=[Depends(get_principal)])
async def delete_scheduler_task(
    task_id: int,
    principal: Principal = Depends(get_principal),
    session: AsyncSession = Depends(get_session),
) -> dict:
    """Remove an organizer task: content:manage or the task creator."""
    row = (
        await session.execute(
            select(SchedulerTask).where(SchedulerTask.id == task_id)
        )
    ).scalar_one_or_none()
    if row is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Task not found")
    await _ensure_task_delete_allowed(principal, row)
    await session.delete(row)
    await session.commit()
    return {"deleted": task_id}
