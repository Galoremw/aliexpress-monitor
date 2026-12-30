"""Synchronize the real AliExpress managed listings export into the ERP catalog."""

from __future__ import annotations

from datetime import datetime
from decimal import Decimal, InvalidOperation
import json
from pathlib import Path
import re
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.db.models import OnlineListing


EXPORT_PATH = (
    Path(__file__).resolve().parents[2]
    / "docs"
    / "evidence"
    / "real_online_listings_dianxiaomi.json"
)
FULL_MANAGED_FULFILLMENT = "FULL_MANAGED"


def _read_export() -> list[dict[str, Any]]:
    if not EXPORT_PATH.is_file():
        raise FileNotFoundError(f"real online listings export not found: {EXPORT_PATH}")
    payload = json.loads(EXPORT_PATH.read_text(encoding="utf-8-sig"))
    if not isinstance(payload, list):
        raise ValueError("real online listings export must contain a JSON array")
    if not all(isinstance(item, dict) for item in payload):
        raise ValueError("real online listings export contains a non-object listing")
    if not payload:
        raise ValueError("real online listings export is empty; refusing to clear current listings")
    return payload


def _parse_datetime(value: Any) -> datetime:
    if not value:
        return datetime.utcnow()
    text = str(value).strip().replace("Z", "+00:00")
    parsed = datetime.fromisoformat(text)
    # The source export has local timestamps without offsets; preserve that source value.
    return parsed.replace(tzinfo=None)


def _price_value(value: Any) -> float:
    if isinstance(value, (int, float, Decimal)):
        return float(value)
    match = re.search(r"-?\d+(?:\.\d+)?", str(value or ""))
    if not match:
        return 0.0
    try:
        return float(Decimal(match.group(0)))
    except InvalidOperation:
        return 0.0


def _normalize_listing(source: dict[str, Any]) -> dict[str, Any]:
    product_id = str(source.get("productId") or "").strip()
    store_name = str(source.get("storeName") or "").strip()
    title = str(source.get("title") or "").strip()
    if not product_id or not store_name or not title:
        raise ValueError("real online listing is missing productId, storeName, or title")

    variants: list[dict[str, Any]] = []
    for source_variant in source.get("variants") or []:
        if not isinstance(source_variant, dict):
            continue
        sku = str(source_variant.get("sku") or "").strip()
        if not sku:
            continue
        price_text = str(source_variant.get("price") or "").strip()
        price = _price_value(source_variant.get("price"))
        try:
            stock = max(0, int(source_variant.get("stock") or 0))
        except (TypeError, ValueError):
            stock = 0
        # Keep the source field names and aliases consumed by older board clients.
        variants.append(
            {
                "sku": sku,
                "price": price,
                "price_text": price_text,
                "stock": stock,
                "sku_code": sku,
                "supply_price": price,
            }
        )

    return {
        "product_id": product_id,
        "store_name": store_name,
        "title": title,
        "category_name": str(source.get("category") or "").strip() or None,
        "fulfillment_type": FULL_MANAGED_FULFILLMENT,
        "status": "SELLING",
        "image_url": str(source.get("imageUrl") or "").strip() or None,
        "variants_json": variants,
        "notes": None,
        "created_at": _parse_datetime(source.get("createdTime")),
        "updated_at": _parse_datetime(source.get("updatedTime")),
    }


def load_online_listings_export() -> list[dict[str, Any]]:
    """Read and normalize the authoritative local export."""
    return [_normalize_listing(item) for item in _read_export()]


ONLINE_LISTING_STORES = tuple(
    dict.fromkeys(item["store_name"] for item in load_online_listings_export())
)


def ensure_online_listing_seed(db: Session) -> int:
    """Idempotently replace stale demo rows with the authoritative real listing export."""
    normalized_rows = load_online_listings_export()
    expected_ids = {item["product_id"] for item in normalized_rows}
    existing = list(db.scalars(select(OnlineListing).order_by(OnlineListing.id)))
    existing_by_product: dict[str, OnlineListing] = {}
    changed = 0
    for row in existing:
        if row.product_id not in expected_ids or row.product_id in existing_by_product:
            db.delete(row)
            changed += 1
        else:
            existing_by_product[row.product_id] = row

    fields = (
        "store_name",
        "title",
        "category_name",
        "fulfillment_type",
        "status",
        "image_url",
        "variants_json",
        "notes",
        "created_at",
        "updated_at",
    )
    for listing in normalized_rows:
        row = existing_by_product.get(listing["product_id"])
        if row is None:
            db.add(OnlineListing(**listing))
            changed += 1
            continue
        differs = False
        for field in fields:
            current = getattr(row, field)
            desired = listing[field]
            if field in {"created_at", "updated_at"} and current is not None:
                current = current.replace(tzinfo=None)
            if current != desired:
                setattr(row, field, desired)
                differs = True
        if differs:
            changed += 1

    if changed:
        db.commit()
    return changed
