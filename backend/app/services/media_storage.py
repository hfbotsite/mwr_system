"""Media file storage for Content Intelligence (MVP-013).

Local-directory storage with configurable root (``MEDIA_STORAGE_DIR``).
Files are stored under content-item-scoped subdirectories. The S3 adapter
replaces this when credentials are provisioned (TECH item — file_key
already modelled in MediaAsset).
"""

import os
import secrets
from pathlib import Path

from fastapi import UploadFile

from app.core.config import get_settings

ALLOWED_CONTENT_TYPES = {"image/jpeg", "image/png", "image/webp"}
ALLOWED_EXTENSIONS = {".jpg", ".jpeg", ".png", ".webp"}
MAX_FILE_SIZE = 10 * 1024 * 1024  # 10 MB


def _storage_root() -> Path:
    root = os.environ.get("MEDIA_STORAGE_DIR", "./media_storage")
    path = Path(root)
    path.mkdir(parents=True, exist_ok=True)
    return path


def validate_upload(content_type: str, filename: str, size: int) -> str | None:
    """Return an error reason, or None if the upload is acceptable."""
    if content_type not in ALLOWED_CONTENT_TYPES:
        return f"Unsupported content type: {content_type}"
    ext = Path(filename).suffix.lower()
    if ext not in ALLOWED_EXTENSIONS:
        return f"Unsupported file extension: {ext}"
    if size > MAX_FILE_SIZE:
        return f"File too large: {size} bytes (max {MAX_FILE_SIZE})"
    return None


def save_media_file(
    content_item_id: int,
    filename: str,
    content: bytes,
) -> str:
    """Save uploaded bytes to the media storage directory; returns the
    relative file key used in MediaAsset.file_key."""
    item_dir = _storage_root() / str(content_item_id)
    item_dir.mkdir(parents=True, exist_ok=True)
    ext = Path(filename).suffix.lower()
    key = secrets.token_hex(8)
    file_path = item_dir / f"{key}{ext}"
    file_path.write_bytes(content)
    return str(file_path.relative_to(_storage_root()))


def resolve_media_path(file_key: str) -> Path:
    """Resolve a stored file_key to an absolute path (must stay inside the
    storage root — path traversal guard)."""
    root = _storage_root().resolve()
    full = (root / file_key).resolve()
    if not full.is_relative_to(root):
        raise ValueError(f"path traversal detected: {file_key}")
    return full
