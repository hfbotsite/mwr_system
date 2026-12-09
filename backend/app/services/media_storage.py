"""Media file storage for Content Intelligence (MVP-013).

Local-directory storage with configurable root (``MEDIA_STORAGE_DIR``).
Files are stored under content-item-scoped subdirectories. The S3 adapter
replaces this when credentials are provisioned (TECH item — file_key
already modelled in MediaAsset).
"""

import os
import secrets
from pathlib import Path

# MEDIA_STORAGE_DIR is read from the process environment directly: compose
# sets it as a real env var for api (write) and bot (read) over the shared
# tgi_media volume; pydantic .env values do NOT populate os.environ, so a
# Settings field would silently diverge — env var is the single source.

ALLOWED_CONTENT_TYPES = {"image/jpeg", "image/png", "image/webp"}
ALLOWED_EXTENSIONS = {".jpg", ".jpeg", ".png", ".webp"}
MAX_FILE_SIZE = 10 * 1024 * 1024  # 10 MB
# D-061: Telegram accepts a video of up to 50 MB from a bot.
VIDEO_CONTENT_TYPE = "video/mp4"
VIDEO_EXTENSION = ".mp4"
MAX_VIDEO_SIZE = 50 * 1024 * 1024


def _storage_root() -> Path:
    return Path(os.environ.get("MEDIA_STORAGE_DIR", "./media_storage"))


def validate_upload(content_type: str, filename: str, size: int) -> str | None:
    """Return an error reason, or None if the upload is acceptable."""
    if content_type == VIDEO_CONTENT_TYPE:
        if Path(filename).suffix.lower() != VIDEO_EXTENSION:
            return f"Unsupported file extension for a video: {filename}"
        if size > MAX_VIDEO_SIZE:
            return f"File too large: a video may be up to {MAX_VIDEO_SIZE} bytes"
        return None
    if content_type not in ALLOWED_CONTENT_TYPES:
        return f"Unsupported content type: {content_type}"
    ext = Path(filename).suffix.lower()
    if ext not in ALLOWED_EXTENSIONS:
        return f"Unsupported file extension: {ext}"
    if size > MAX_FILE_SIZE:
        return f"File too large: {size} bytes (max {MAX_FILE_SIZE})"
    return None


def sniff_media_magic(content: bytes) -> str | None:
    """Byte-header check: content_type and the filename are client-declared,
    so the actual bytes are verified against the allowed image formats."""
    if content[:3] == b"\xff\xd8\xff":  # JPEG
        return None
    if content[:8] == b"\x89PNG\r\n\x1a\n":  # PNG
        return None
    if content[:4] == b"RIFF" and content[8:12] == b"WEBP":  # WebP
        return None
    return "File content does not look like a JPEG/PNG/WebP image"


def sniff_video_magic(content: bytes) -> str | None:
    """D-061: byte-header check of an MP4 video (ISO base media file)."""
    if content[4:8] == b"ftyp":
        return None
    return "File content does not look like an MP4 video"


def save_media_file(
    content_item_id: int,
    filename: str,
    content: bytes,
) -> str:
    """Save uploaded bytes to the media storage directory; returns the
    relative file key used in MediaAsset.file_key (POSIX separators —
    OS-independent keys survive DB moves between environments)."""
    item_dir = _storage_root() / str(content_item_id)
    item_dir.mkdir(parents=True, exist_ok=True)
    ext = Path(filename).suffix.lower()
    key = secrets.token_hex(8)
    file_path = item_dir / f"{key}{ext}"
    file_path.write_bytes(content)
    return file_path.relative_to(_storage_root()).as_posix()


def resolve_media_path(file_key: str) -> Path:
    """Resolve a stored file_key to an absolute path (must stay inside the
    storage root — path traversal guard). No mkdir here: read paths must not
    create directories as a side effect (container cwd is read-only)."""
    root = _storage_root().resolve()
    full = (root / file_key).resolve()
    if not full.is_relative_to(root):
        raise ValueError(f"path traversal detected: {file_key}")
    return full
