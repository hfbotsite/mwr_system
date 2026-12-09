"""Media upload endpoint (MVP-013): photo upload for content items.

Uploads a photo (jpeg/png/webp ≤10MB) for a content item, saves it to the
media storage directory, creates a MediaAsset row with rights_status='confirmed'
(own staff upload — rights owned by the platform).
"""

from fastapi import (
    APIRouter,
    Depends,
    Form,
    HTTPException,
    UploadFile,
    status,
)
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.auth import Principal, ServicePrincipal, get_principal, require_permission
from app.core.db import get_session
from app.models.content import ContentItem, MediaAsset
from app.services.content import MAX_PHOTOS_PER_POST
from app.services.media_storage import VIDEO_CONTENT_TYPE, sniff_video_magic
from app.services.media_storage import (
    validate_upload,
    sniff_media_magic,
    save_media_file,
)

router = APIRouter()


def _actor_id(principal: Principal) -> int | None:
    return None if isinstance(principal, ServicePrincipal) else principal.user.id


@router.post(
    "/content/items/{item_id}/media/upload",
    response_model=dict,
    status_code=status.HTTP_201_CREATED,
    dependencies=[Depends(require_permission("content:manage"))],
)
async def upload_media(
    item_id: int,
    file: UploadFile,
    language: str = Form(""),
    principal: Principal = Depends(get_principal),
    session: AsyncSession = Depends(get_session),
) -> dict:
    """Upload a photo or a video (mp4, up to 50 MB) for a content item
    (multipart/form-data, field: file; D-061: optional field ``language``
    — "ru" or "en" — makes the file specific to that language's channel;
    without it the file goes to every channel)."""
    if language not in ("", "ru", "en"):
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_CONTENT,
            "language must be empty, ru or en",
        )
    item = (
        await session.execute(
            select(ContentItem).where(ContentItem.id == item_id)
        )
    ).scalar_one_or_none()
    if item is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Content item not found")

    # Telegram media-group cap (MVP-014): no more than MAX_PHOTOS_PER_POST
    # ACTIVE (non-denied) assets per item — denied ones are out of delivery
    # anyway, so denying a broken asset frees a quota slot for its
    # replacement upload (the documented recovery path, D-028).
    asset_count = (
        await session.execute(
            select(func.count())
            .select_from(MediaAsset)
            .where(
                MediaAsset.content_item_id == item_id,
                MediaAsset.rights_status != "denied",
            )
        )
    ).scalar_one()
    if asset_count >= MAX_PHOTOS_PER_POST:
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_CONTENT,
            f"Too many photos for one post: max {MAX_PHOTOS_PER_POST}",
        )

    error = validate_upload(
        file.content_type or "",
        file.filename or "",
        file.size or 0,
    )
    if error:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, error)

    content = await file.read()
    # The bytes must match the DECLARED type: a picture named .mp4 is not
    # stored as a video (delivery would fail on it later).
    is_video = file.content_type == VIDEO_CONTENT_TYPE
    magic_error = (
        sniff_video_magic(content) if is_video else sniff_media_magic(content)
    )
    if magic_error:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, magic_error)

    file_key = save_media_file(item_id, file.filename or "photo.jpg", content)

    asset = MediaAsset(
        content_item_id=item_id,
        file_key=file_key,
        rights_status="confirmed",  # own staff upload
        rights_note="own staff upload",
        created_by=_actor_id(principal),
        kind="video" if is_video else "photo",
        language=language or None,
    )
    session.add(asset)
    await session.commit()
    await session.refresh(asset)
    return {
        "id": asset.id,
        "file_key": asset.file_key,
        "rights_status": asset.rights_status,
        "content_type": file.content_type,
        "kind": asset.kind,
        "language": asset.language,
    }
