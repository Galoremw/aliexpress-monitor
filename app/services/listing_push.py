"""Save-only Dianxiaomi listing bridge adapter."""

from __future__ import annotations

import hashlib
import ipaddress
import json
import socket
from typing import Any
from urllib.error import HTTPError, URLError
from urllib.parse import urlsplit
from urllib.request import Request, urlopen

from app.core.config import get_settings
from app.db.models import ProductListingDraft


_DIANXIAOMI_VARIANT_EXPORT_FIELDS = frozenset(
    {"variant_name", "sku_code", "supply_cost", "suggested_price", "stock", "image_url"}
)


class ListingPushError(RuntimeError):
    def __init__(self, message: str, *, status: str = "failed", status_code: int = 502):
        super().__init__(message)
        self.status = status
        self.status_code = status_code


def _require_public_dns(hostname: str, port: int, *, label: str) -> None:
    try:
        literal = ipaddress.ip_address(hostname)
        resolved_addresses = {literal}
    except ValueError:
        try:
            records = socket.getaddrinfo(hostname, port, type=socket.SOCK_STREAM)
            resolved_addresses = {
                ipaddress.ip_address(record[4][0].split("%", 1)[0])
                for record in records
            }
        except (OSError, ValueError) as error:
            raise ListingPushError(
                f"{label} did not resolve to a public address; this handoff remains pending",
                status="pending",
                status_code=202,
            ) from error
    if not resolved_addresses or any(not address.is_global for address in resolved_addresses):
        raise ListingPushError(
            f"{label} DNS includes a private, loopback, link-local, or non-public address; this handoff remains pending",
            status="pending",
            status_code=202,
        )


def _normalized_public_base_url(value: str | None) -> str:
    if not value:
        raise ListingPushError(
            "BASE_URL must be configured before using the Dianxiaomi listing bridge",
            status="not_configured",
            status_code=503,
        )
    try:
        parsed = urlsplit(value.strip())
    except ValueError as error:
        raise ListingPushError(
            "BASE_URL must be a valid public HTTPS origin; this handoff remains pending",
            status="not_configured",
            status_code=503,
        ) from error
    hostname = (parsed.hostname or "").lower().rstrip(".")
    if (
        parsed.scheme.lower() != "https"
        or not hostname
        or parsed.username
        or parsed.password
        or parsed.path not in {"", "/"}
        or parsed.query
        or parsed.fragment
        or hostname == "localhost"
        or hostname.endswith((".local", ".internal"))
    ):
        raise ListingPushError(
            "BASE_URL must be a public HTTPS origin reachable by the approved bridge",
            status="not_configured",
            status_code=503,
        )
    try:
        parsed.port
    except ValueError as error:
        raise ListingPushError(
            "BASE_URL must be a valid public HTTPS origin reachable by the approved bridge",
            status="not_configured",
            status_code=503,
        ) from error
    _require_public_dns(hostname, parsed.port or 443, label="BASE_URL")
    return value.strip().rstrip("/")


def _require_external_image_url(value: str, base_url: str) -> str:
    url = value.strip()
    try:
        parsed = urlsplit(url)
        base = urlsplit(base_url)
    except ValueError as error:
        raise ListingPushError(
            "Dianxiaomi bridge handoff requires a valid absolute HTTPS image URL; this draft remains pending",
            status="pending",
            status_code=202,
        ) from error
    hostname = (parsed.hostname or "").lower().rstrip(".")
    base_hostname = (base.hostname or "").lower().rstrip(".")
    if (
        parsed.scheme.lower() != "https"
        or not hostname
        or parsed.username
        or parsed.password
        or hostname == base_hostname
        or hostname == "localhost"
        or hostname.endswith((".local", ".internal"))
    ):
        raise ListingPushError(
            "Dianxiaomi bridge handoff requires an absolute HTTPS image URL that is not an authenticated ERP preview; this draft remains pending",
            status="pending",
            status_code=202,
        )
    try:
        parsed.port
    except ValueError as error:
        raise ListingPushError(
            "Dianxiaomi bridge handoff requires a valid absolute HTTPS image URL; this draft remains pending",
            status="pending",
            status_code=202,
        ) from error
    _require_public_dns(hostname, parsed.port or 443, label="Image URL")
    return url


def _post_json(
    url: str,
    payload: dict[str, Any],
    token: str,
    *,
    idempotency_key: str,
    timeout: float = 20,
) -> dict[str, Any]:
    request = Request(
        url,
        data=json.dumps(payload, ensure_ascii=False).encode("utf-8"),
        headers={
            "Authorization": f"Bearer {token}",
            "Content-Type": "application/json; charset=utf-8",
            "Accept": "application/json",
            "Idempotency-Key": idempotency_key,
        },
        method="POST",
    )
    try:
        with urlopen(request, timeout=timeout) as response:
            if response.status not in (200, 201, 202):
                raise ListingPushError(f"Dianxiaomi bridge returned HTTP {response.status}")
            raw = response.read().decode("utf-8")
            return json.loads(raw) if raw else {}
    except HTTPError as error:
        body = error.read().decode("utf-8", errors="replace")
        if error.code == 408 or error.code == 429 or error.code >= 500:
            raise ListingPushError(
                f"Dianxiaomi bridge returned HTTP {error.code} without confirming a save; the handoff remains pending",
                status="pending",
                status_code=202,
            ) from error
        raise ListingPushError(f"Dianxiaomi bridge returned HTTP {error.code}: {body[:500]}") from error
    except (URLError, TimeoutError, OSError) as error:
        raise ListingPushError(
            f"Dianxiaomi bridge could not confirm a save-only handoff: {error}; the handoff remains pending",
            status="pending",
            status_code=202,
        ) from error
    except (UnicodeDecodeError, json.JSONDecodeError) as error:
        raise ListingPushError("Dianxiaomi bridge returned invalid JSON") from error


def dianxiaomi_listing_payload(draft: ProductListingDraft) -> dict[str, Any]:
    """Build the local pending-queue snapshot; it may contain protected preview URLs."""
    return {
        "source": "aliexpress-monitor",
        "target": "collection_box",
        "save_only": True,
        "draft_only": True,
        "publish": False,
        "draft_id": draft.id,
        "platform": draft.platform,
        "store_name": draft.store_name,
        "title": draft.title,
        "category_path": draft.category_path,
        "attributes": draft.attributes_json or {},
        "variants": [
            {
                key: variant[key]
                for key in _DIANXIAOMI_VARIANT_EXPORT_FIELDS
                if key in variant
            }
            for variant in (draft.variants_json or [])
        ],
        "images": draft.images_json or [],
        "packaging": draft.packaging_json or {},
        "logistics": draft.logistics_json or {},
        "selling_points": draft.selling_points_json or [],
        "desktop_description": draft.desktop_description,
        "mobile_description": draft.mobile_description,
    }


def dianxiaomi_bridge_payload(
    draft: ProductListingDraft, *, base_url: str | None
) -> dict[str, Any]:
    payload = dianxiaomi_listing_payload(draft)
    normalized_base_url = _normalized_public_base_url(base_url)
    payload["source_base_url"] = normalized_base_url
    payload["images"] = [
        {
            **image,
            "url": _require_external_image_url(str(image.get("url") or ""), normalized_base_url),
        }
        for image in payload["images"]
    ]
    payload["variants"] = [
        {
            **variant,
            **(
                {"image_url": _require_external_image_url(str(variant["image_url"]), normalized_base_url)}
                if variant.get("image_url")
                else {}
            ),
        }
        for variant in payload["variants"]
    ]
    return payload


def listing_payload_idempotency_key(payload: dict[str, Any]) -> str:
    serialized = json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(serialized.encode("utf-8")).hexdigest()


def push_to_dianxiaomi(
    draft: ProductListingDraft,
    *,
    base_url: str | None,
    idempotency_key: str | None = None,
) -> dict[str, Any]:
    settings = get_settings()
    if not settings.dianxiaomi_listing_api_url or not settings.dianxiaomi_listing_api_token:
        raise ListingPushError(
            "Dianxiaomi listing bridge URL and token are required",
            status="not_configured",
            status_code=503,
        )
    payload = dianxiaomi_bridge_payload(draft, base_url=base_url)
    key = idempotency_key or listing_payload_idempotency_key(payload)
    response = _post_json(
        settings.dianxiaomi_listing_api_url,
        payload,
        settings.dianxiaomi_listing_api_token,
        idempotency_key=key,
    )
    if not isinstance(response, dict):
        raise ListingPushError("Dianxiaomi bridge returned a non-object response")

    response_status = str(response.get("status") or "").strip().lower()
    response_target = str(response.get("target") or "").strip().lower()
    if response_status in {"failed", "error", "rejected", "published", "listed", "live", "active"}:
        raise ListingPushError(str(response.get("message") or f"Dianxiaomi bridge reported status {response_status}"))
    if response_status not in {"saved", "pending", "accepted", "queued"}:
        raise ListingPushError("Dianxiaomi bridge response has a missing or unsupported status")
    if response_target not in {"collection_box", "pending_draft"}:
        raise ListingPushError("Dianxiaomi bridge response has a missing or unsupported target")
    if response.get("save_only") is not True or response.get("draft_only") is not True:
        raise ListingPushError("Dianxiaomi bridge response did not confirm save-only draft handling")
    if response.get("publish") is not False or any(
        response.get(flag) is True for flag in ("published", "is_published", "listed", "is_listed")
    ):
        raise ListingPushError("Dianxiaomi bridge response did not confirm that publishing was disabled")

    external_id = response.get("external_id") or response.get("id") or response.get("draft_id")
    return {
        "status": "saved" if response_status == "saved" else "pending",
        "target": response_target,
        "external_id": str(external_id) if external_id else None,
        "response": response,
    }
