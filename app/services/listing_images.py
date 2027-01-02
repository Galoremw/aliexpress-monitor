"""Validated local image storage for product listing drafts."""

from __future__ import annotations

import os
import re
from pathlib import Path
from uuid import uuid4

from fastapi import UploadFile

from app.core.config import get_settings


MAX_LISTING_IMAGE_BYTES = 10 * 1024 * 1024
LISTING_IMAGE_MIME_TYPES = {
    "image/jpeg": "jpg",
    "image/jpg": "jpg",
    "image/png": "png",
    "image/gif": "gif",
    "image/webp": "webp",
}
LISTING_IMAGE_FILENAME = re.compile(r"^[0-9a-f]{32}\.(?:jpg|png|gif|webp)$")
_IMAGE_SIGNATURES = {
    "jpg": lambda content: content.startswith(b"\xff\xd8\xff"),
    "png": lambda content: content.startswith(b"\x89PNG\r\n\x1a\n"),
    "gif": lambda content: content.startswith((b"GIF87a", b"GIF89a")),
    "webp": lambda content: (
        len(content) >= 12 and content[:4] == b"RIFF" and content[8:12] == b"WEBP"
    ),
}


def listing_image_directory(draft_id: int, *, allow_public_static_read: bool = False) -> Path:
    template = get_settings().listing_image_upload_dir
    has_draft_token = "{draft_id}" in template
    try:
        value = template.format(draft_id=draft_id)
    except (KeyError, ValueError) as error:
        raise RuntimeError("LISTING_IMAGE_UPLOAD_DIR must be a path template using {draft_id}") from error
    directory = Path(value).expanduser()
    if not has_draft_token:
        directory = directory / str(draft_id)
    repository_root = Path(__file__).resolve().parents[2]
    if not directory.is_absolute():
        directory = repository_root / directory
    static_path = Path(os.path.abspath(repository_root / "app" / "static"))
    directory_path = Path(os.path.abspath(directory))
    directory = directory.resolve()
    static_root = (repository_root / "app" / "static").resolve()
    is_under_static = (
        directory_path == static_path
        or directory_path.is_relative_to(static_path)
        or directory == static_root
        or directory.is_relative_to(static_root)
    )
    if not allow_public_static_read and is_under_static:
        raise RuntimeError("LISTING_IMAGE_UPLOAD_DIR must resolve outside the public app/static mount")
    return directory


def save_listing_image(draft_id: int, upload: UploadFile) -> tuple[str, int, str]:
    content = bytearray()
    while True:
        chunk = upload.file.read(64 * 1024)
        if not chunk:
            break
        content.extend(chunk)
        if len(content) > MAX_LISTING_IMAGE_BYTES:
            raise ValueError("Image uploads must be 10 MB or smaller")

    detected_extension = next(
        (
            extension
            for extension, matches in _IMAGE_SIGNATURES.items()
            if matches(content)
        ),
        None,
    )
    declared_type = (upload.content_type or "").split(";", 1)[0].strip().lower()
    declared_extension = LISTING_IMAGE_MIME_TYPES.get(declared_type)
    if detected_extension is None or (declared_type and declared_type != "application/octet-stream" and declared_extension != detected_extension):
        raise ValueError("Only valid JPEG, PNG, GIF, and WebP image files are accepted")

    directory = listing_image_directory(draft_id)
    directory.mkdir(parents=True, exist_ok=True)
    filename = f"{uuid4().hex}.{detected_extension}"
    path = directory / filename
    with path.open("xb") as destination:
        destination.write(content)
    media_type = "image/jpeg" if detected_extension == "jpg" else f"image/{detected_extension}"
    return filename, len(content), media_type
