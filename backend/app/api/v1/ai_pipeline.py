"""D-079: the AI publishing pipeline API — settings, sources, runs.

Mutations and manual runs are owner-only (`ai_pipeline:manage`); reads
ride on `content:read` (the pipeline produces ordinary Studio content).
"""

from datetime import time as time_type
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel, ConfigDict, field_validator
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.auth import Principal, get_principal, require_permission
from app.core.db import get_session, get_session_factory
from app.models.ai_pipeline import AiRun, AiRunStep, AiSource
from app.services.ai_pipeline import get_settings_row, run_pipeline

router = APIRouter()

SOURCE_KINDS = ("telegram", "instagram", "rss", "manual")
USAGE_MODES = ("text_media", "text_only", "media_only")


class SettingsOut(BaseModel):
    enabled: bool
    publish_from_local: str
    publish_to_local: str
    diversity_days: int
    planned_at_utc: Optional[str] = None
    # D-079a: per-block tuning
    topic_lookback_days: int = 30
    source_min_text_len: int = 40
    prompt_template: Optional[str] = None
    media_enabled: bool = True
    media_max_photos: int = 10
    cta_text: Optional[str] = None


class SettingsPatch(BaseModel):
    enabled: Optional[bool] = None
    publish_from_local: Optional[str] = None
    publish_to_local: Optional[str] = None
    diversity_days: Optional[int] = None
    # D-079a: per-block tuning
    topic_lookback_days: Optional[int] = None
    source_min_text_len: Optional[int] = None
    prompt_template: Optional[str] = None
    media_enabled: Optional[bool] = None
    media_max_photos: Optional[int] = None
    cta_text: Optional[str] = None

    @field_validator("publish_from_local", "publish_to_local")
    @classmethod
    def _time_format(cls, value: Optional[str]) -> Optional[str]:
        if value is None:
            return value
        time_type.fromisoformat(value)
        return value

    @field_validator("diversity_days", "topic_lookback_days", "source_min_text_len")
    @classmethod
    def _int_ranges(cls, value: Optional[int], info) -> Optional[int]:
        ranges = {
            "diversity_days": (1, 365),
            "topic_lookback_days": (1, 365),
            "source_min_text_len": (20, 2000),
        }
        if value is not None:
            low, high = ranges[info.field_name]
            if not (low <= value <= high):
                raise ValueError(f"{info.field_name} must be {low}..{high}")
        return value

    @field_validator("media_max_photos")
    @classmethod
    def _photos(cls, value: Optional[int]) -> Optional[int]:
        if value is not None and not (1 <= value <= 10):
            raise ValueError("media_max_photos must be 1..10 (Telegram allows up to 10)")
        return value

    @field_validator("prompt_template")
    @classmethod
    def _prompt(cls, value: Optional[str]) -> Optional[str]:
        if value is not None:
            cleaned = value.strip()
            if not cleaned:
                # an empty template resets to the built-in prompt
                return ""
            if "{source_text}" not in cleaned:
                raise ValueError(
                    "prompt_template must contain the {source_text} placeholder"
                )
            if "{limit}" not in cleaned:
                raise ValueError(
                    "prompt_template must contain the {limit} placeholder"
                )
            return cleaned[:8000]
        return value

    @field_validator("cta_text")
    @classmethod
    def _cta(cls, value: Optional[str]) -> Optional[str]:
        if value is not None:
            cleaned = value.strip()
            return cleaned[:500] or None
        return value


class SourceIn(BaseModel):
    kind: str
    handle: str
    label: Optional[str] = None
    language: Optional[str] = None
    usage_mode: str = "text_media"
    enabled: bool = True
    note: Optional[str] = None

    @field_validator("kind")
    @classmethod
    def _kind(cls, value: str) -> str:
        if value not in SOURCE_KINDS:
            raise ValueError(f"kind must be one of {SOURCE_KINDS}")
        return value

    @field_validator("usage_mode")
    @classmethod
    def _usage(cls, value: str) -> str:
        if value not in USAGE_MODES:
            raise ValueError(f"usage_mode must be one of {USAGE_MODES}")
        return value

    @field_validator("handle")
    @classmethod
    def _handle(cls, value: str) -> str:
        cleaned = value.strip().lstrip("@").replace("https://t.me/", "")
        if not cleaned or not all(
            ch.isalnum() or ch == "_" for ch in cleaned
        ):
            raise ValueError("handle must be a channel @name (letters, digits, _)")
        return cleaned


class SourcePatch(BaseModel):
    """Partial source update (security audit P3: a patch that only
    changes one field must not reset the rest — e.g. re-enabling a
    disabled source)."""

    kind: Optional[str] = None
    handle: Optional[str] = None
    label: Optional[str] = None
    language: Optional[str] = None
    usage_mode: Optional[str] = None
    enabled: Optional[bool] = None
    note: Optional[str] = None

    @field_validator("kind")
    @classmethod
    def _kind(cls, value: Optional[str]) -> Optional[str]:
        if value is not None and value not in SOURCE_KINDS:
            raise ValueError(f"kind must be one of {SOURCE_KINDS}")
        return value

    @field_validator("usage_mode")
    @classmethod
    def _usage(cls, value: Optional[str]) -> Optional[str]:
        if value is not None and value not in USAGE_MODES:
            raise ValueError(f"usage_mode must be one of {USAGE_MODES}")
        return value

    @field_validator("handle")
    @classmethod
    def _handle(cls, value: Optional[str]) -> Optional[str]:
        if value is None:
            return value
        cleaned = value.strip().lstrip("@").replace("https://t.me/", "")
        if not cleaned or not all(ch.isalnum() or ch == "_" for ch in cleaned):
            raise ValueError("handle must be a channel @name (letters, digits, _)")
        return cleaned


class SourceOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    kind: str
    handle: str
    label: Optional[str] = None
    language: Optional[str] = None
    usage_mode: str
    enabled: bool
    note: Optional[str] = None


class RunStepOut(BaseModel):
    step: str
    status: str
    detail: Optional[str] = None


class RunOut(BaseModel):
    id: int
    run_date: str
    trigger: str
    status: str
    topic: Optional[str] = None
    detail: Optional[str] = None
    error: Optional[str] = None
    steps: list[RunStepOut] = []


def _fmt_time(value: time_type) -> str:
    return value.strftime("%H:%M")


async def _settings_out(session: AsyncSession) -> SettingsOut:
    row = await get_settings_row(session)
    return SettingsOut(
        enabled=row.enabled,
        publish_from_local=_fmt_time(row.publish_from_local),
        publish_to_local=_fmt_time(row.publish_to_local),
        diversity_days=row.diversity_days,
        topic_lookback_days=row.topic_lookback_days,
        source_min_text_len=row.source_min_text_len,
        prompt_template=row.prompt_template,
        media_enabled=row.media_enabled,
        media_max_photos=row.media_max_photos,
        cta_text=row.cta_text,
        planned_at_utc=(
            row.planned_at_utc.isoformat() if row.planned_at_utc else None
        ),
    )


@router.get("/ai-pipeline/settings",
            dependencies=[Depends(require_permission("content:read"))])
async def read_settings(
    principal: Principal = Depends(get_principal),
    session: AsyncSession = Depends(get_session),
) -> SettingsOut:
    return await _settings_out(session)


@router.patch("/ai-pipeline/settings",
              dependencies=[Depends(require_permission("ai_pipeline:manage"))])
async def patch_settings(
    payload: SettingsPatch,
    principal: Principal = Depends(get_principal),
    session: AsyncSession = Depends(get_session),
) -> SettingsOut:
    row = await get_settings_row(session)
    if payload.publish_from_local is not None:
        row.publish_from_local = time_type.fromisoformat(payload.publish_from_local)
    if payload.publish_to_local is not None:
        row.publish_to_local = time_type.fromisoformat(payload.publish_to_local)
    if row.publish_from_local >= row.publish_to_local:
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_CONTENT,
            "publish_from_local must be earlier than publish_to_local",
        )
    if payload.enabled is not None:
        row.enabled = payload.enabled
    if payload.diversity_days is not None:
        row.diversity_days = payload.diversity_days
    if payload.topic_lookback_days is not None:
        row.topic_lookback_days = payload.topic_lookback_days
    if payload.source_min_text_len is not None:
        row.source_min_text_len = payload.source_min_text_len
    if payload.prompt_template is not None:
        # an empty string resets to the built-in prompt
        row.prompt_template = payload.prompt_template or None
    if payload.media_enabled is not None:
        row.media_enabled = payload.media_enabled
    if payload.media_max_photos is not None:
        row.media_max_photos = payload.media_max_photos
    if payload.cta_text is not None:
        row.cta_text = payload.cta_text
    if payload.enabled is not None or payload.publish_from_local is not None \
            or payload.publish_to_local is not None:
        # a schedule change re-plans today's moment
        row.planned_at_utc = None
    from app.core.auth import ServicePrincipal, user_permissions

    row.updated_by = (
        None if isinstance(principal, ServicePrincipal) else principal.user.id
    )
    await session.commit()
    return await _settings_out(session)


@router.get("/ai-pipeline/sources",
            dependencies=[Depends(require_permission("content:read"))])
async def list_sources(
    session: AsyncSession = Depends(get_session),
) -> list[SourceOut]:
    rows = (
        await session.execute(select(AiSource).order_by(AiSource.id))
    ).scalars().all()
    return [SourceOut.model_validate(row) for row in rows]


@router.post("/ai-pipeline/sources", response_model=SourceOut,
             status_code=status.HTTP_201_CREATED,
             dependencies=[Depends(require_permission("ai_pipeline:manage"))])
async def create_source(
    payload: SourceIn,
    session: AsyncSession = Depends(get_session),
) -> AiSource:
    exists = (
        await session.execute(
            select(AiSource).where(
                AiSource.kind == payload.kind, AiSource.handle == payload.handle
            )
        )
    ).scalar_one_or_none()
    if exists is not None:
        raise HTTPException(
            status.HTTP_409_CONFLICT, "such source (kind+handle) already exists"
        )
    row = AiSource(**payload.model_dump())
    session.add(row)
    try:
        await session.commit()
    except IntegrityError as exc:
        await session.rollback()
        raise HTTPException(
            status.HTTP_409_CONFLICT, "such source (kind+handle) already exists"
        ) from exc
    await session.refresh(row)
    return row


@router.patch("/ai-pipeline/sources/{source_id}", response_model=SourceOut,
              dependencies=[Depends(require_permission("ai_pipeline:manage"))])
async def patch_source(
    source_id: int,
    payload: SourcePatch,
    session: AsyncSession = Depends(get_session),
) -> AiSource:
    row = await session.get(AiSource, source_id)
    if row is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Source not found")
    for field, value in payload.model_dump(exclude_unset=True).items():
        setattr(row, field, value)
    try:
        await session.commit()
    except IntegrityError as exc:
        await session.rollback()
        raise HTTPException(
            status.HTTP_409_CONFLICT, "such source (kind+handle) already exists"
        ) from exc
    await session.refresh(row)
    return row


@router.delete("/ai-pipeline/sources/{source_id}",
               status_code=204,
               dependencies=[Depends(require_permission("ai_pipeline:manage"))])
async def delete_source(
    source_id: int,
    session: AsyncSession = Depends(get_session),
) -> None:
    row = await session.get(AiSource, source_id)
    if row is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Source not found")
    await session.delete(row)
    await session.commit()


@router.post("/ai-pipeline/run", response_model=RunOut,
             dependencies=[Depends(require_permission("ai_pipeline:manage"))])
async def run_now(
    session_factory=Depends(get_session_factory),
) -> RunOut:
    """Manual «Выполнить сейчас»: one full pipeline run (works even with
    the toggle off — that is how the owner tests the conveyor). A manual
    run does NOT consume the day's scheduled slot."""
    async with session_factory() as session:
        running = (
            await session.execute(
                select(AiRun.id).where(AiRun.status == "running").limit(1)
            )
        ).scalar_one_or_none()
    if running is not None:
        raise HTTPException(
            status.HTTP_409_CONFLICT, "another pipeline run is in progress"
        )
    run = await run_pipeline(session_factory, trigger="manual")
    return await _run_out(session_factory, run.id)


async def _run_out(session_factory, run_id: int) -> RunOut:
    async with session_factory() as session:
        run = await session.get(AiRun, run_id)
        if run is None:
            raise HTTPException(status.HTTP_404_NOT_FOUND, "Run not found")
        steps = (
            await session.execute(
                select(AiRunStep).where(AiRunStep.run_id == run_id).order_by(AiRunStep.id)
            )
        ).scalars().all()
        return RunOut(
            id=run.id,
            run_date=run.run_date.isoformat(),
            trigger=run.trigger,
            status=run.status,
            topic=run.topic,
            detail=run.detail,
            error=run.error,
            steps=[RunStepOut(step=s.step, status=s.status, detail=s.detail) for s in steps],
        )


@router.get("/ai-pipeline/runs", response_model=list[RunOut],
            dependencies=[Depends(require_permission("content:read"))])
async def list_runs(
    limit: int = 20,
    session: AsyncSession = Depends(get_session),
) -> list[RunOut]:
    rows = (
        await session.execute(
            select(AiRun).order_by(AiRun.id.desc()).limit(min(limit, 100))
        )
    ).scalars().all()
    steps = (
        await session.execute(
            select(AiRunStep).where(AiRunStep.run_id.in_([r.id for r in rows] or [0]))
            .order_by(AiRunStep.id)
        )
    ).scalars().all()
    by_run: dict[int, list[RunStepOut]] = {}
    for s in steps:
        by_run.setdefault(s.run_id, []).append(
            RunStepOut(step=s.step, status=s.status, detail=s.detail)
        )
    return [
        RunOut(
            id=r.id,
            run_date=r.run_date.isoformat(),
            trigger=r.trigger,
            status=r.status,
            topic=r.topic,
            detail=r.detail,
            error=r.error,
            steps=by_run.get(r.id, []),
        )
        for r in rows
    ]
