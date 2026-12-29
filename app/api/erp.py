"""Product listing draft APIs used by the ERP workbench."""

from __future__ import annotations

from datetime import datetime, timezone
from decimal import Decimal, ROUND_HALF_UP
from itertools import permutations
import unicodedata
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Query, status
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.auth import require_authenticated
from app.db.models import ProductListingDraft
from app.db.session import get_db


router = APIRouter(
    prefix="/api/erp/listing-drafts",
    tags=["ERP product listing drafts"],
    dependencies=[Depends(require_authenticated)],
)


class VariantInput(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    variant_name: str = Field(default="", max_length=255)
    sku_code: str = Field(default="", max_length=128)
    supply_cost: float = Field(default=0, ge=0)
    suggested_price: float | None = Field(default=None, ge=0)
    price_manual: bool = False
    stock: int = Field(default=0, ge=0)
    image_url: str = Field(default="", max_length=2048)


class ListingImageInput(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    url: str = Field(min_length=1, max_length=2048)
    role: Literal["main_white", "marketing", "gallery"] = "gallery"
    order: int = Field(default=0, ge=0)
    variant_sku: str = Field(default="", max_length=128)


class PackagingInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    product_type: Literal["ordinary", "printed_3d"] = "ordinary"
    length_cm: float | None = Field(default=None, gt=0)
    width_cm: float | None = Field(default=None, gt=0)
    height_cm: float | None = Field(default=None, gt=0)
    total_weight_kg: float | None = Field(default=None, ge=0)
    material: Literal["PLA", "PETG"] | None = None
    sliced_weight_g: float | None = Field(default=None, ge=0)


class ListingDraftWrite(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    platform: Literal["aliexpress", "managed"] = "aliexpress"
    store_name: str = Field(default="", max_length=255)
    title: str = Field(default="", max_length=512)
    category_path: str = Field(default="", max_length=512)
    attributes: dict[str, str] = Field(default_factory=dict)
    variants: list[VariantInput] = Field(default_factory=list, max_length=500)
    images: list[ListingImageInput] = Field(default_factory=list, max_length=100)
    packaging: PackagingInput = Field(default_factory=PackagingInput)
    selling_points: list[str] = Field(default_factory=list, max_length=50)
    desktop_description: str = Field(default="", max_length=50000)
    mobile_description: str = Field(default="", max_length=50000)
    status: Literal["DRAFT", "READY"] = "DRAFT"


_CARTONS = (
    {"name": "12号半纸箱", "length_cm": 13, "width_cm": 8, "height_cm": 5, "weight_g": 30},
    {"name": "10号半纸箱", "length_cm": 17.5, "width_cm": 9.5, "height_cm": 5.75, "weight_g": 50},
    {"name": "10号纸箱", "length_cm": 18, "width_cm": 10, "height_cm": 12, "weight_g": 50},
    {"name": "9号纸箱", "length_cm": 20, "width_cm": 11, "height_cm": 14, "weight_g": 65},
    {"name": "7号纸箱", "length_cm": 23, "width_cm": 13, "height_cm": 16, "weight_g": 95},
)


def calculate_suggested_price(supply_cost: float | Decimal) -> float:
    """Approved listing formula: (base cost + CNY 1 + CNY 0.40) * 2.1."""
    value = (Decimal(str(supply_cost)) + Decimal("1.00") + Decimal("0.40")) * Decimal("2.1")
    return float(value.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP))


def _carton_for(packaging: PackagingInput) -> dict | None:
    if not all((packaging.length_cm, packaging.width_cm, packaging.height_cm)):
        return None
    item_dims = (packaging.length_cm, packaging.width_cm, packaging.height_cm)
    matches = []
    for carton in _CARTONS:
        carton_dims = (carton["length_cm"], carton["width_cm"], carton["height_cm"])
        if any(all(box >= item for box, item in zip(carton_dims, orientation)) for orientation in permutations(item_dims)):
            matches.append(carton)
    return min(matches, key=lambda box: box["length_cm"] * box["width_cm"] * box["height_cm"]) if matches else None


def calculate_logistics(packaging_data: dict) -> dict:
    packaging = PackagingInput.model_validate(packaging_data or {})
    carton = _carton_for(packaging)
    product_weight_g = packaging.total_weight_kg * 1000 if packaging.total_weight_kg is not None else None
    weight_source = "entered_weight"
    if product_weight_g is None and packaging.product_type == "printed_3d" and packaging.sliced_weight_g is not None:
        product_weight_g = packaging.sliced_weight_g
        weight_source = "sliced_weight"
    result = {
        "status": "PREDICTED" if carton else "NO_FIT" if all((packaging.length_cm, packaging.width_cm, packaging.height_cm)) else "INCOMPLETE",
        "carton": None,
        "product_weight_g": product_weight_g,
        "predicted_gross_weight_g": None,
        "box_weight_g": carton["weight_g"] if carton else None,
        "buffer_weight_g": 5 if carton else None,
        "weight_source": weight_source if product_weight_g is not None else None,
    }
    if carton:
        result["carton"] = {
            "name": carton["name"],
            "length_cm": carton["length_cm"],
            "width_cm": carton["width_cm"],
            "height_cm": carton["height_cm"],
        }
        if product_weight_g is not None:
            result["predicted_gross_weight_g"] = round(product_weight_g + carton["weight_g"] + 5, 2)
    return result


def _title_review(title: str) -> dict:
    punctuation = any(unicodedata.category(character).startswith("P") for character in title)
    return {
        "length": len(title),
        "length_ok": 115 <= len(title) <= 128,
        "has_punctuation": punctuation,
        "valid": 115 <= len(title) <= 128 and not punctuation,
    }


def serialize_draft(draft: ProductListingDraft) -> dict:
    description = "\n".join(
        [*draft.selling_points_json, draft.desktop_description, draft.mobile_description]
    )
    return {
        "id": draft.id,
        "platform": draft.platform,
        "store_name": draft.store_name,
        "title": draft.title,
        "title_review": _title_review(draft.title),
        "category_path": draft.category_path,
        "attributes": draft.attributes_json,
        "variants": draft.variants_json,
        "images": draft.images_json,
        "packaging": draft.packaging_json,
        "logistics": draft.logistics_json,
        "selling_points": draft.selling_points_json,
        "desktop_description": draft.desktop_description,
        "mobile_description": draft.mobile_description,
        "tbc_warning": "[TBC]" in description.upper(),
        "status": draft.status,
        "platform_push_status": draft.platform_push_status,
        "dianxiaomi_push_status": draft.dianxiaomi_push_status,
        "created_at": draft.created_at,
        "updated_at": draft.updated_at,
    }


def _apply_payload(draft: ProductListingDraft, payload: ListingDraftWrite) -> None:
    values = payload.model_dump(mode="json")
    draft.platform = values["platform"]
    draft.store_name = values["store_name"]
    draft.title = values["title"]
    draft.category_path = values["category_path"]
    draft.attributes_json = {key.strip(): value.strip() for key, value in values["attributes"].items() if key.strip()}
    draft.variants_json = [
        {
            **variant,
            "suggested_price": variant["suggested_price"]
            if variant["price_manual"] and variant["suggested_price"] is not None
            else calculate_suggested_price(variant["supply_cost"]),
        }
        for variant in values["variants"]
    ]
    draft.images_json = sorted(values["images"], key=lambda image: image["order"])
    draft.packaging_json = values["packaging"]
    draft.logistics_json = calculate_logistics(values["packaging"])
    draft.selling_points_json = [point.strip() for point in values["selling_points"] if point.strip()]
    draft.desktop_description = values["desktop_description"]
    draft.mobile_description = values["mobile_description"]
    draft.status = values["status"]
    draft.updated_at = datetime.now(timezone.utc)


@router.get("")
def list_listing_drafts(
    limit: int = Query(default=100, ge=1, le=500), db: Session = Depends(get_db)
) -> list[dict]:
    drafts = db.scalars(
        select(ProductListingDraft).order_by(ProductListingDraft.updated_at.desc(), ProductListingDraft.id.desc()).limit(limit)
    )
    return [serialize_draft(draft) for draft in drafts]


@router.post("", status_code=status.HTTP_201_CREATED)
def create_listing_draft(
    payload: ListingDraftWrite, db: Session = Depends(get_db)
) -> dict:
    draft = ProductListingDraft()
    _apply_payload(draft, payload)
    db.add(draft)
    db.commit()
    db.refresh(draft)
    return serialize_draft(draft)


@router.get("/{draft_id}")
def get_listing_draft(draft_id: int, db: Session = Depends(get_db)) -> dict:
    draft = db.get(ProductListingDraft, draft_id)
    if draft is None:
        raise HTTPException(status_code=404, detail="Listing draft not found")
    return serialize_draft(draft)


@router.put("/{draft_id}")
def update_listing_draft(
    draft_id: int, payload: ListingDraftWrite, db: Session = Depends(get_db)
) -> dict:
    draft = db.get(ProductListingDraft, draft_id)
    if draft is None:
        raise HTTPException(status_code=404, detail="Listing draft not found")
    _apply_payload(draft, payload)
    db.commit()
    db.refresh(draft)
    return serialize_draft(draft)


@router.post("/{draft_id}/push/platform-draft", status_code=status.HTTP_501_NOT_IMPLEMENTED)
def push_to_platform_draft_box(draft_id: int, db: Session = Depends(get_db)) -> dict:
    if db.get(ProductListingDraft, draft_id) is None:
        raise HTTPException(status_code=404, detail="Listing draft not found")
    return {"status": "not_connected", "target": "platform_draft_box", "message": "Platform draft API integration is reserved."}


@router.post("/{draft_id}/push/dianxiaomi-collection", status_code=status.HTTP_501_NOT_IMPLEMENTED)
def push_to_dianxiaomi_collection(draft_id: int, db: Session = Depends(get_db)) -> dict:
    if db.get(ProductListingDraft, draft_id) is None:
        raise HTTPException(status_code=404, detail="Listing draft not found")
    return {"status": "not_connected", "target": "dianxiaomi_collection", "message": "Dianxiaomi collection integration is reserved."}
