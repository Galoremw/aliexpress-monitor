"""Bound listing-image request bodies before Starlette parses multipart data."""

from __future__ import annotations

from email.parser import BytesParser
from email.policy import default
import json
import re
from typing import Any, Awaitable, Callable

from app.services.listing_images import MAX_LISTING_IMAGE_BYTES


MAX_MULTIPART_OVERHEAD_BYTES = 64 * 1024
MAX_LISTING_UPLOAD_BODY_BYTES = MAX_LISTING_IMAGE_BYTES + MAX_MULTIPART_OVERHEAD_BYTES
_LISTING_UPLOAD_PATH = re.compile(r"^/api/erp/listing-drafts/\d+/images$")
ASGIReceive = Callable[[], Awaitable[dict[str, Any]]]
ASGISend = Callable[[dict[str, Any]], Awaitable[None]]


async def _send_error(send: ASGISend, status_code: int, detail: str) -> None:
    body = json.dumps({"detail": detail}).encode("utf-8")
    await send(
        {
            "type": "http.response.start",
            "status": status_code,
            "headers": [
                (b"content-type", b"application/json; charset=utf-8"),
                (b"content-length", str(len(body)).encode("ascii")),
            ],
        }
    )
    await send({"type": "http.response.body", "body": body})


def _validate_multipart(content_type: bytes, body: bytes) -> tuple[int, str | None]:
    try:
        header = content_type.decode("latin-1")
        message = BytesParser(policy=default).parsebytes(
            f"Content-Type: {header}\r\nMIME-Version: 1.0\r\n\r\n".encode("latin-1")
            + body
        )
    except (UnicodeError, ValueError):
        return 400, "Invalid multipart upload"
    if message.get_content_type() != "multipart/form-data" or not message.is_multipart():
        return 415, "Listing image uploads must use multipart/form-data"

    files = []
    for part in message.iter_parts():
        field_name = part.get_param("name", header="content-disposition")
        filename = part.get_filename()
        if field_name != "file" or filename is None:
            return 400, "The upload must contain exactly one file field named file"
        files.append(part)
        content = part.get_payload(decode=True) or b""
        if len(content) > MAX_LISTING_IMAGE_BYTES:
            return 413, "Image uploads must be 10 MB or smaller"
    if len(files) != 1:
        return 400, "The upload must contain exactly one file field named file"
    return 0, None


class ListingUploadBodyLimitMiddleware:
    """Reject oversized and malformed upload bodies before multipart spooling."""

    def __init__(self, app) -> None:
        self.app = app

    async def __call__(self, scope: dict[str, Any], receive: ASGIReceive, send: ASGISend) -> None:
        if (
            scope.get("type") != "http"
            or scope.get("method") != "POST"
            or not _LISTING_UPLOAD_PATH.fullmatch(scope.get("path", ""))
        ):
            await self.app(scope, receive, send)
            return

        headers = {key.lower(): value for key, value in scope.get("headers", [])}
        raw_length = headers.get(b"content-length")
        if raw_length is not None:
            try:
                if int(raw_length) > MAX_LISTING_UPLOAD_BODY_BYTES:
                    await _send_error(send, 413, "Listing image request body is too large")
                    return
            except ValueError:
                await _send_error(send, 400, "Invalid Content-Length")
                return

        chunks: list[bytes] = []
        total_size = 0
        while True:
            message = await receive()
            if message["type"] == "http.disconnect":
                return
            if message["type"] != "http.request":
                continue
            chunk = message.get("body", b"")
            total_size += len(chunk)
            if total_size > MAX_LISTING_UPLOAD_BODY_BYTES:
                await _send_error(send, 413, "Listing image request body is too large")
                return
            chunks.append(chunk)
            if not message.get("more_body", False):
                break

        content_type = headers.get(b"content-type", b"")
        if not content_type.lower().startswith(b"multipart/form-data"):
            await _send_error(send, 415, "Listing image uploads must use multipart/form-data")
            return
        body = b"".join(chunks)
        status_code, detail = _validate_multipart(content_type, body)
        if status_code:
            await _send_error(send, status_code, detail or "Invalid multipart upload")
            return

        replayed = False

        async def replay_receive() -> dict[str, Any]:
            nonlocal replayed
            if replayed:
                return {"type": "http.disconnect"}
            replayed = True
            return {"type": "http.request", "body": body, "more_body": False}

        await self.app(scope, replay_receive, send)
