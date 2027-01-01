"""Idempotent import of real Dianxiaomi online listings and product images."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Iterable
from urllib.parse import urlsplit

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.db.models import CommodityProduct, OnlineListing
from app.db.session import get_session_factory


DEFAULT_LISTINGS_PATH = (
    Path(__file__).resolve().parents[2]
    / "docs"
    / "evidence"
    / "real_online_listings_dianxiaomi.json"
)
_IMAGE_EXTENSIONS = {".gif", ".jpeg", ".jpg", ".png", ".webp"}


def _first_value(row: dict[str, Any], *names: str) -> Any:
    for name in names:
        value = row.get(name)
        if value not in (None, ""):
            return value
    return None


def _listing_records(value: Any) -> list[dict[str, Any]]:
    if isinstance(value, list):
        return [row for row in value if isinstance(row, dict)]
    if not isinstance(value, dict):
        return []
    for key in ("listings", "items", "records", "products", "data", "result"):
        child = value.get(key)
        if isinstance(child, list):
            return [row for row in child if isinstance(row, dict)]
        if isinstance(child, dict):
            records = _listing_records(child)
            if records:
                return records
    return []


def _load_records(source_path: Path | str) -> list[dict[str, Any]]:
    path = Path(source_path)
    with path.open("r", encoding="utf-8-sig") as source:
        records = _listing_records(json.load(source))
    if not records:
        raise ValueError(f"No listing records found in {path}")
    return records


def _image_url(row: dict[str, Any]) -> str | None:
    value = _first_value(row, "image_url", "imageUrl", "main_image", "mainImage", "image")
    if isinstance(value, dict):
        value = _first_value(value, "url", "image_url", "imageUrl", "src")
    return value.strip() if isinstance(value, str) and value.strip() else None


def _variant_rows(row: dict[str, Any]) -> list[dict[str, Any]]:
    values = _first_value(
        row,
        "variants",
        "variantList",
        "variant_list",
        "skus",
        "skuList",
        "sku_list",
    )
    if isinstance(values, list):
        return [_normalize_variant(item) for item in values]
    if isinstance(values, dict):
        nested = _first_value(values, "items", "list", "variants", "skus")
        if isinstance(nested, list):
            return [_normalize_variant(item) for item in nested]
    sku = _first_value(row, "sku_code", "skuCode", "sku", "sellerSku", "seller_sku")
    return [{"sku_code": str(sku)}] if sku is not None else []


def _normalize_variant(value: Any) -> dict[str, Any]:
    variant = value if isinstance(value, dict) else {"sku_code": str(value)}
    sku = _variant_sku(variant)
    if sku is not None:
        variant = {**variant, "sku_code": sku}
    if "supply_price" not in variant:
        price = _first_value(variant, "supplyPrice", "price", "priceValue")
        if price is not None:
            variant["supply_price"] = price
    if "stock" not in variant:
        stock = _first_value(variant, "quantity", "inventory", "stockQuantity")
        if stock is not None:
            variant["stock"] = stock
    return variant


def _variant_sku(variant: dict[str, Any]) -> str | None:
    sku = _first_value(
        variant,
        "sku_code",
        "skuCode",
        "sku",
        "sellerSku",
        "seller_sku",
        "merchantSku",
        "merchant_sku",
    )
    if isinstance(sku, dict):
        sku = _first_value(sku, "code", "sku", "skuCode", "sellerSku")
    if not isinstance(sku, str) or not sku.strip():
        return None
    return sku.strip()


def _valid_gallery_image(value: Any) -> bool:
    if not isinstance(value, str) or not value.strip():
        return False
    candidate = value.strip()
    parts = urlsplit(candidate)
    if parts.scheme.lower() in {"http", "https"} and parts.netloc:
        return True
    normalized = candidate.replace("\\", "/")
    return Path(normalized).suffix.lower() in _IMAGE_EXTENSIONS


def sync_real_online_listings(
    db: Session,
    listings: Iterable[dict[str, Any]] | None = None,
    *,
    source_path: Path | str = DEFAULT_LISTINGS_PATH,
) -> dict[str, int]:
    """Upsert listings, then fill missing commodity galleries by variant SKU.

    Pass ``listings`` for an in-memory batch, or omit it to read the checked-in
    Dianxiaomi evidence JSON. Existing valid commodity gallery images are kept.
    """
    rows = list(listings) if listings is not None else _load_records(source_path)
    existing = list(db.scalars(select(OnlineListing)))
    exact_listings = {(item.product_id, item.store_name): item for item in existing}
    by_product_id: dict[str, list[OnlineListing]] = {}
    for item in existing:
        by_product_id.setdefault(item.product_id, []).append(item)

    commodity_by_sku = {
        product.sku.strip().casefold(): product
        for product in db.scalars(select(CommodityProduct))
        if product.sku and product.sku.strip()
    }
    counts = {
        "listings_seen": len(rows),
        "listings_created": 0,
        "listings_updated": 0,
        "commodity_products_updated": 0,
        "listings_skipped": 0,
    }
    touched_products: set[int] = set()

    for row in rows:
        if not isinstance(row, dict):
            counts["listings_skipped"] += 1
            continue
        product_id_value = _first_value(
            row, "product_id", "productId", "item_id", "itemId", "id", "aliexpressProductId"
        )
        if product_id_value is None:
            counts["listings_skipped"] += 1
            continue
        product_id = str(product_id_value).strip()
        if not product_id:
            counts["listings_skipped"] += 1
            continue

        store_value = _first_value(row, "store_name", "storeName", "shop_name", "shopName", "store")
        store_name = str(store_value).strip() if store_value is not None else "Choice"
        listing = exact_listings.get((product_id, store_name))
        if listing is None and len(by_product_id.get(product_id, [])) == 1:
            listing = by_product_id[product_id][0]

        title_value = _first_value(row, "title", "product_title", "productTitle", "name")
        title = str(title_value).strip() if title_value is not None else product_id
        category_value = _first_value(row, "category_name", "categoryName", "category")
        fulfillment_value = _first_value(row, "fulfillment_type", "fulfillmentType")
        status_value = str(_first_value(row, "status", "listing_status", "listingStatus") or "SELLING").upper()
        status_value = status_value if status_value in {"SELLING", "PENDING", "AUDITING", "REJECTED", "DELISTED"} else "SELLING"
        image_url = _image_url(row)
        variants = _variant_rows(row)

        if listing is None:
            listing = OnlineListing(
                product_id=product_id,
                store_name=store_name,
                title=title,
                category_name=str(category_value).strip() if category_value is not None else None,
                fulfillment_type=str(fulfillment_value).strip()
                if fulfillment_value
                else "\u56fd\u5185\u5c65\u7ea6",
                status=status_value,
                image_url=image_url,
                variants_json=[],
            )
            db.add(listing)
            exact_listings[(product_id, store_name)] = listing
            by_product_id.setdefault(product_id, []).append(listing)
            counts["listings_created"] += 1
        else:
            listing.store_name = store_name
            listing.title = title
            if category_value is not None:
                listing.category_name = str(category_value).strip()
            if fulfillment_value:
                listing.fulfillment_type = str(fulfillment_value).strip()
            listing.status = status_value
            if image_url:
                listing.image_url = image_url
            counts["listings_updated"] += 1

        listing.variants_json = variants
        if image_url:
            for variant in variants:
                sku = _variant_sku(variant)
                commodity = commodity_by_sku.get(sku.casefold()) if sku else None
                if commodity is None:
                    continue
                gallery = commodity.gallery_json if isinstance(commodity.gallery_json, list) else []
                if any(_valid_gallery_image(item) for item in gallery):
                    continue
                variant_image = _image_url(variant) or image_url
                if not _valid_gallery_image(variant_image):
                    continue
                commodity.gallery_json = [variant_image]
                touched_products.add(commodity.id)

    db.commit()
    counts["commodity_products_updated"] = len(touched_products)
    return counts


def sync_images(
    source_path: Path | str = DEFAULT_LISTINGS_PATH,
) -> dict[str, int]:
    """Standalone idempotent entry point for the existing application database."""
    with get_session_factory()() as db:
        return sync_real_online_listings(db, source_path=source_path)


if __name__ == "__main__":
    print(json.dumps(sync_images(), ensure_ascii=False, indent=2))
