"""Content Intelligence endpoints (MVP-008).

All routes are staff-only (content:read / content:manage / content:publish
— RBAC v6, D-024 pattern). Delivery of approved publications happens in the
bot outbox loop (process_pending_publications).
"""

import json

from datetime import datetime, timezone

from fastapi import APIRouter, Depends, HTTPException, Query, status
from fastapi.responses import FileResponse
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import get_settings
from app.core.auth import Principal, ServicePrincipal, get_principal, require_permission
from app.core.db import get_session, get_session_factory, get_session_factory
from app.models.audience import AiResult
from app.models.content import (
    CampaignExpense,
    ContentItem,
    ContentPublication,
    ContentSource,
    ContentTranslation,
    MediaAsset,
    PublishingChannel,
)
from app.models.marketing import ShareLink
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
    retry_failed_publication,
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
    return ItemOut.model_validate(item)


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
    """Delete a material that was never published (owner request): removes
    the item with its translations and media (DB rows + stored files).
    Only allowed while the material has no publications."""
    item = (
        await session.execute(select(ContentItem).where(ContentItem.id == item_id))
    ).scalar_one_or_none()
    if item is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Content item not found")
    pubs = (
        await session.execute(
            select(ContentPublication).where(
                ContentPublication.content_item_id == item_id
            )
        )
    ).scalars().all()
    if pubs:
        raise HTTPException(
            status.HTTP_409_CONFLICT,
            "По материалу есть публикации — удаление недоступно",
        )
    import os

    from app.services.media_storage import resolve_media_path

    translations = (
        await session.execute(
            select(ContentTranslation).where(
                ContentTranslation.content_item_id == item_id
            )
        )
    ).scalars().all()
    for t in translations:
        await session.delete(t)
    assets = (
        await session.execute(
            select(MediaAsset).where(MediaAsset.content_item_id == item_id)
        )
    ).scalars().all()
    for a in assets:
        try:
            os.remove(resolve_media_path(a.file_key))
        except (OSError, ValueError):
            pass  # файл уже отсутствует / некорректный ключ — строку всё равно удаляем
    await session.delete(item)
    await session.commit()
    return {"deleted": item_id}


@router.delete("/content/publications/{publication_id}",
               dependencies=[Depends(require_permission("content:publish"))])
async def delete_publication(
    publication_id: int,
    session: AsyncSession = Depends(get_session),
) -> dict:
    """Delete a publication that was NEVER published to Telegram (owner
    request). Published rows stay as append-only audit."""
    publication = (
        await session.execute(
            select(ContentPublication).where(
                ContentPublication.id == publication_id
            )
        )
    ).scalar_one_or_none()
    if publication is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Publication not found")
    if publication.status in ("published", "approved"):
        raise HTTPException(
            status.HTTP_409_CONFLICT,
            "Опубликованные и одобренные (ждут доставки) публикации удалить "
            "нельзя — удаление доступно только для ещё не ушедших в Telegram",
        )
    await session.delete(publication)
    await session.commit()
    return {"deleted": publication_id}


@router.post("/content/publications/{publication_id}/deliver",
             dependencies=[Depends(require_permission("content:publish"))])
async def deliver_publication_immediately(
    publication_id: int,
    session: AsyncSession = Depends(get_session),
) -> dict:
    """Deliver ONE approved publication to Telegram right now (owner
    request), bypassing the bot outbox poll. Requires BOT_TOKEN; the
    publication must be in status approved (failed -> retry first)."""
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
    settings = get_settings()
    try:
        outcome = await deliver_publication_now(
            publication_id, get_session_factory, settings.bot_token
        )
    except RuntimeError as exc:
        raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, str(exc)) from exc
    await session.commit()
    return {"outcome": outcome, "status": "published" if outcome["delivered"] else "failed"}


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
        )
    except ValueError as exc:
        raise _value_error_422(exc) from exc
    return PublicationOut.model_validate(publication)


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
    return PublicationListOut(
        total=total or 0,
        items=[PublicationOut.model_validate(r) for r in rows.scalars().all()],
    )


@router.post("/content/publications/{publication_id}/approve",
             response_model=PublicationOut,
             dependencies=[Depends(require_permission("content:publish"))])
async def approve_publication(
    publication_id: int,
    auto_translate: bool = True,
    principal: Principal = Depends(get_principal),
    session: AsyncSession = Depends(get_session),
) -> PublicationOut:
    publication = await set_publication_status(
        session, publication_id, "approved", _actor_id(principal)
    )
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


@router.post("/content/publications/{publication_id}/retry",
             response_model=PublicationOut,
             dependencies=[Depends(require_permission("content:publish"))])
async def retry_publication(
    publication_id: int,
    session: AsyncSession = Depends(get_session),
) -> PublicationOut:
    """Requeue a failed delivery (failed -> approved; bot delivers again)."""
    publication = await retry_failed_publication(session, publication_id)
    if publication is None:
        raise HTTPException(
            status.HTTP_404_NOT_FOUND, "Failed publication not found"
        )
    return PublicationOut.model_validate(publication)


# --- Campaign expenses (MVP-010, D-013 interim: original currency as-is,
# aggregation groups by currency without conversion; append-only) ---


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
