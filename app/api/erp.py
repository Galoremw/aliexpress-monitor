"""Product listing drafts, online listings, inventory and procurement ERP APIs."""

from __future__ import annotations

from datetime import datetime, timezone
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
from itertools import permutations
import os
from pathlib import Path
import re
from typing import Any, Literal
import unicodedata
from urllib.parse import parse_qs, quote

from fastapi import APIRouter, Depends, File, HTTPException, Query, Request, UploadFile, status
from fastapi.responses import FileResponse
from pydantic import BaseModel, ConfigDict, Field, ValidationError, model_validator
from sqlalchemy import String, cast, func, or_, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, joinedload, selectinload

from app.core.auth import require_authenticated
from app.core.config import get_settings
from app.db.models import (
    CommodityProduct,
    ErpStock,
    ErpStockTransaction,
    InventoryStock,
    InventoryTransaction,
    ListingDianxiaomiHandoff,
    ListingComplianceTemplate,
    OnlineListing,
    Product,
    ProductListingDraft,
    PurchasingOrder,
    PurchasingOrderItem,
    Warehouse,
    WarehouseLocation,
)
from app.db.session import get_db
from app.services.inventory import adjust_stock, search_commodity_products
from app.services.listing_images import LISTING_IMAGE_FILENAME, listing_image_directory, save_listing_image
from app.services.listing_push import (
    ListingPushError,
    dianxiaomi_bridge_payload,
    dianxiaomi_listing_payload,
    listing_payload_idempotency_key,
    push_to_dianxiaomi,
)
from app.services.online_listings_seed import ensure_online_listing_seed
from app.services.procurement import receive_purchasing_order


router = APIRouter(
    prefix="/api/erp",
    tags=["ERP"],
    dependencies=[Depends(require_authenticated)],
)

listing_drafts_router = APIRouter(
    prefix="/listing-drafts",
    tags=["ERP product listing drafts"],
)

online_listings_router = APIRouter(
    prefix="/online-listings",
    tags=["ERP online listings"],
)

ONLINE_LISTING_STATUSES = ("SELLING", "PENDING", "AUDITING", "REJECTED", "DELISTED")
_IMAGE_MEDIA_TYPES = {
    ".gif": "image/gif",
    ".jpeg": "image/jpeg",
    ".jpg": "image/jpeg",
    ".png": "image/png",
    ".webp": "image/webp",
}
_SKU_GENERATION_VALUE_KEY = "_sku_generated_value"
_SKU_GENERATION_SOURCE_KEY = "_sku_generated_source"
_SKU_GENERATION_SOURCE = "explicit_server_generation_v1"


def normalize_sku_code(value: str) -> str:
    normalized = unicodedata.normalize("NFKC", value).upper().strip()
    normalized = "".join(
        character if unicodedata.category(character)[0] in {"L", "N"} else "-"
        for character in normalized
    )
    return re.sub(r"-+", "-", normalized).strip("-")


def _expected_generated_sku(config: dict, variant: dict) -> str | None:
    spec_fragment = variant.get("sku_fragment") or variant.get("variant_name") or ""
    parts = [
        normalize_sku_code(config.get("shop_prefix", "")),
        normalize_sku_code(config.get("model_code", "")),
        normalize_sku_code(spec_fragment),
    ]
    return "-".join(parts) if all(parts) else None


def product_image_url(gallery_json: Any) -> str | None:
    """Return the first renderable gallery entry, proxying local/NAS image paths."""
    if not isinstance(gallery_json, (list, tuple)):
        return None
    for image in gallery_json:
        if not isinstance(image, str):
            continue
        candidate = image.strip()
        if not candidate:
            continue
        if candidate.lower().startswith(("http://", "https://")):
            return candidate
        extension = os.path.splitext(candidate.replace("\\", "/"))[1].lower()
        if extension in _IMAGE_MEDIA_TYPES:
            return f"/api/erp/images/nas-thumbnail?path={quote(candidate, safe='')}"
    return None


@router.get("/images/nas-thumbnail")
def nas_thumbnail(path: str = Query(..., min_length=1, max_length=4096)):
    """Serve image files referenced by commodity galleries, including NAS UNC paths."""
    normalized = path.replace("\\", "/")
    if "\x00" in path or any(part == ".." for part in normalized.split("/")):
        raise HTTPException(status_code=400, detail="invalid image path")
    extension = os.path.splitext(normalized)[1].lower()
    media_type = _IMAGE_MEDIA_TYPES.get(extension)
    if media_type is None:
        raise HTTPException(status_code=400, detail="path must reference an image file")
    try:
        exists = os.path.isfile(path)
    except (OSError, ValueError):
        exists = False
    if not exists:
        raise HTTPException(status_code=404, detail="image not found")
    from fastapi.responses import FileResponse

    return FileResponse(path, media_type=media_type)


# ---------------------------------------------------------------------------
# Online Listings Board APIs
# ---------------------------------------------------------------------------


@online_listings_router.get("")
def list_online_listings(
    store: str | None = Query(default=None, max_length=128),
    category: str | None = Query(default=None, max_length=128),
    status_filter: str | None = Query(
        default=None,
        alias="status",
        pattern="^(SELLING|PENDING|AUDITING|REJECTED|DELISTED)$",
    ),
    keyword: str | None = Query(default=None, max_length=256),
    fulfillment_type: str | None = Query(default=None, max_length=32),
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=25, ge=1, le=100),
    db: Session = Depends(get_db),
) -> dict:
    ensure_online_listing_seed(db)
    base_conditions = []
    if store:
        base_conditions.append(OnlineListing.store_name == store)
    if category:
        base_conditions.append(OnlineListing.category_name == category)

    count_statement = select(OnlineListing.status, func.count()).group_by(OnlineListing.status)
    if base_conditions:
        count_statement = count_statement.where(*base_conditions)
    status_counts = {status: 0 for status in ONLINE_LISTING_STATUSES}
    status_counts.update(
        {str(status): int(count) for status, count in db.execute(count_statement)}
    )

    conditions = list(base_conditions)
    if status_filter:
        conditions.append(OnlineListing.status == status_filter)
    if fulfillment_type:
        conditions.append(OnlineListing.fulfillment_type == fulfillment_type)
    if keyword:
        match = f"%{keyword.strip()}%"
        conditions.append(
            or_(
                OnlineListing.title.ilike(match),
                OnlineListing.product_id.ilike(match),
                cast(OnlineListing.variants_json, String).ilike(match),
            )
        )

    query = select(OnlineListing)
    total_query = select(func.count()).select_from(OnlineListing)
    if conditions:
        query = query.where(*conditions)
        total_query = total_query.where(*conditions)
    total = int(db.scalar(total_query) or 0)
    listings = db.scalars(
        query.order_by(OnlineListing.updated_at.desc(), OnlineListing.id.desc())
        .offset((page - 1) * page_size)
        .limit(page_size)
    )
    selling_variants = list(
        db.scalars(
            select(OnlineListing.variants_json).where(OnlineListing.status == "SELLING")
        )
    )
    variant_count = sum(len(variants or []) for variants in selling_variants)
    stock_total = sum(
        max(0, int(variant.get("stock") or 0))
        for variants in selling_variants
        for variant in (variants or [])
        if isinstance(variant, dict)
    )
    stores = list(
        db.scalars(
            select(OnlineListing.store_name).distinct().order_by(OnlineListing.store_name)
        )
    )
    categories = list(
        db.scalars(
            select(OnlineListing.category_name)
            .where(OnlineListing.category_name.is_not(None))
            .distinct()
            .order_by(OnlineListing.category_name)
        )
    )
    return {
        "items": [
            {
                "id": listing.id,
                "product_id": listing.product_id,
                "store_name": listing.store_name,
                "title": listing.title,
                "category_name": listing.category_name,
                "fulfillment_type": listing.fulfillment_type,
                "status": listing.status,
                "image_url": listing.image_url,
                "variants": listing.variants_json,
                "notes": listing.notes,
                "created_at": listing.created_at,
                "updated_at": listing.updated_at,
            }
            for listing in listings
        ],
        "total": total,
        "page": page,
        "page_size": page_size,
        "status_counts": status_counts,
        "summary": {
            "selling_listings": int(
                db.scalar(
                    select(func.count()).select_from(OnlineListing).where(OnlineListing.status == "SELLING")
                )
                or 0
            ),
            "variant_count": variant_count,
            "stock_total": stock_total,
        },
        "stores": stores,
        "categories": categories,
    }


# ---------------------------------------------------------------------------
# Listing Workbench & Formula Helpers
# ---------------------------------------------------------------------------


class VariantInput(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    variant_name: str = Field(default="", max_length=255)
    sku_code: str = Field(default="", max_length=128)
    sku_fragment: str = Field(default="", max_length=128)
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


class ResponsiblePersonInput(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    name: str | None = Field(default=None, max_length=128)
    organization: str | None = Field(default=None, max_length=255)
    address: str | None = Field(default=None, max_length=512)
    postal_code: str | None = Field(default=None, max_length=32)
    city: str | None = Field(default=None, max_length=128)
    country: str | None = Field(default=None, max_length=128)
    email: str | None = Field(default=None, max_length=254)
    phone: str | None = Field(default=None, max_length=64)


class PackageDimensionsInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    length_cm: float | None = Field(default=None, gt=0)
    width_cm: float | None = Field(default=None, gt=0)
    height_cm: float | None = Field(default=None, gt=0)


class WeightAdjustmentInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    mode: Literal["none", "add_grams", "multiply", "minimum_grams"] = "none"
    value: float = Field(default=0, ge=0)


class ListingComplianceInput(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    hs_code: str | None = Field(default=None, max_length=32)
    customs_name_en: str | None = Field(default=None, max_length=255)
    customs_name_zh: str | None = Field(default=None, max_length=255)
    eu_responsible_person_option_id: str | None = Field(default=None, max_length=64)
    eu_responsible_person: ResponsiblePersonInput | None = None
    origin_country: str | None = Field(default=None, max_length=128)
    material: str | None = Field(default=None, max_length=128)
    package_dimensions: PackageDimensionsInput | None = None
    weight_adjustment: WeightAdjustmentInput | None = None


class ResponsiblePersonOptionInput(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    option_id: str = Field(min_length=1, max_length=64)
    label: str = Field(min_length=1, max_length=128)
    person: ResponsiblePersonInput


class ListingComplianceTemplateWrite(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    name: str = Field(default="", max_length=128)
    store_name: str = Field(default="", max_length=255)
    category_path: str = Field(default="", max_length=512)
    defaults: ListingComplianceInput = Field(default_factory=ListingComplianceInput)
    responsible_person_options: list[ResponsiblePersonOptionInput] = Field(
        default_factory=list, max_length=50
    )
    is_active: bool = True


class ListingSkuConfigInput(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    shop_prefix: str = Field(default="", max_length=64)
    model_code: str = Field(default="", max_length=64)


class ListingDraftWrite(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    platform: Literal["aliexpress", "managed"] = "aliexpress"
    store_name: str = Field(default="", max_length=255)
    sku_config: ListingSkuConfigInput = Field(default_factory=ListingSkuConfigInput)
    title: str = Field(default="", max_length=512)
    category_path: str = Field(default="", max_length=512)
    compliance_template_id: int | None = Field(default=None, ge=1)
    compliance: ListingComplianceInput | None = None
    attributes: dict[str, str] = Field(default_factory=dict)
    variants: list[VariantInput] = Field(default_factory=list, max_length=500)
    images: list[ListingImageInput] = Field(default_factory=list, max_length=100)
    clear_generated_sku_indexes: list[int] = Field(default_factory=list, max_length=500)
    packaging: PackagingInput = Field(default_factory=PackagingInput)
    selling_points: list[str] = Field(default_factory=list, max_length=50)
    desktop_description: str = Field(default="", max_length=50000)
    mobile_description: str = Field(default="", max_length=50000)
    status: Literal["DRAFT", "READY"] = "DRAFT"

    @model_validator(mode="after")
    def validate_normalized_sku_uniqueness(self) -> "ListingDraftWrite":
        if len(set(self.clear_generated_sku_indexes)) != len(self.clear_generated_sku_indexes):
            raise ValueError("Generated SKU provenance indexes must be unique")
        if any(index < 0 or index >= len(self.variants) for index in self.clear_generated_sku_indexes):
            raise ValueError("Generated SKU provenance index is outside the variant list")
        seen: dict[str, int] = {}
        for index, variant in enumerate(self.variants, start=1):
            if not variant.sku_code.strip():
                continue
            normalized = normalize_sku_code(variant.sku_code)
            if not normalized:
                raise ValueError(f"Variant {index} SKU normalizes to an empty value")
            if normalized in seen:
                raise ValueError(
                    f"Duplicate normalized SKU in variants {seen[normalized]} and {index}: {normalized}"
                )
            seen[normalized] = index
        return self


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


def _deep_merge_json(base: dict[str, Any], overrides: dict[str, Any]) -> dict[str, Any]:
    merged = dict(base)
    for key, value in overrides.items():
        if isinstance(value, dict) and isinstance(merged.get(key), dict):
            merged[key] = _deep_merge_json(merged[key], value)
        else:
            merged[key] = value
    return merged


def _matching_compliance_templates(
    db: Session, store_name: str = "", category_path: str = ""
) -> list[ListingComplianceTemplate]:
    store_name = (store_name or "").strip()
    category_path = (category_path or "").strip()
    candidates = list(
        db.scalars(
            select(ListingComplianceTemplate).where(
                ListingComplianceTemplate.is_active.is_(True),
                ListingComplianceTemplate.store_name.in_(["", store_name]),
                ListingComplianceTemplate.category_path.in_(["", category_path]),
            )
        )
    )
    candidates = [
        item
        for item in candidates
        if (not item.store_name or item.store_name == store_name)
        and (not item.category_path or item.category_path == category_path)
        and (not item.store_name or bool(store_name))
        and (not item.category_path or bool(category_path))
    ]
    return sorted(
        candidates,
        key=lambda item: (
            int(bool(item.store_name == store_name and item.store_name))
            + int(bool(item.category_path == category_path and item.category_path)),
            bool(item.store_name),
            item.updated_at,
            item.id,
        ),
        reverse=True,
    )


def _resolve_compliance_template(
    db: Session,
    store_name: str,
    category_path: str,
    template_id: int | None = None,
) -> ListingComplianceTemplate | None:
    if template_id is not None:
        template = db.get(ListingComplianceTemplate, template_id)
        if template is None or not template.is_active:
            raise HTTPException(status_code=422, detail="Compliance template is unavailable")
        return template
    templates = _matching_compliance_templates(db, store_name, category_path)
    return templates[0] if templates else None


def serialize_compliance_template(template: ListingComplianceTemplate) -> dict[str, Any]:
    return {
        "id": template.id,
        "name": template.name,
        "store_name": template.store_name,
        "category_path": template.category_path,
        "defaults": template.defaults_json or {},
        "responsible_person_options": template.responsible_person_options_json or [],
        "is_active": template.is_active,
        "created_at": template.created_at,
        "updated_at": template.updated_at,
    }


@listing_drafts_router.get("/compliance-templates")
def list_listing_compliance_templates(
    store_name: str = Query(default="", max_length=255),
    category_path: str = Query(default="", max_length=512),
    db: Session = Depends(get_db),
) -> list[dict[str, Any]]:
    return [
        serialize_compliance_template(template)
        for template in _matching_compliance_templates(db, store_name, category_path)
    ]


@listing_drafts_router.post("/compliance-templates", status_code=status.HTTP_201_CREATED)
def create_listing_compliance_template(
    payload: ListingComplianceTemplateWrite, db: Session = Depends(get_db)
) -> dict[str, Any]:
    if not payload.store_name and not payload.category_path:
        raise HTTPException(status_code=422, detail="A shop or category scope is required")
    template = ListingComplianceTemplate(
        name=payload.name,
        store_name=payload.store_name,
        category_path=payload.category_path,
        defaults_json=payload.defaults.model_dump(mode="json", exclude_unset=True),
        responsible_person_options_json=[
            option.model_dump(mode="json", exclude_none=True)
            for option in payload.responsible_person_options
        ],
        is_active=payload.is_active,
    )
    db.add(template)
    try:
        db.commit()
    except IntegrityError as exc:
        db.rollback()
        raise HTTPException(status_code=409, detail="A template already exists for this scope") from exc
    db.refresh(template)
    return serialize_compliance_template(template)


@listing_drafts_router.put("/compliance-templates/{template_id}")
def update_listing_compliance_template(
    template_id: int,
    payload: ListingComplianceTemplateWrite,
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    template = db.get(ListingComplianceTemplate, template_id)
    if template is None:
        raise HTTPException(status_code=404, detail="Compliance template not found")
    if not payload.store_name and not payload.category_path:
        raise HTTPException(status_code=422, detail="A shop or category scope is required")
    template.name = payload.name
    template.store_name = payload.store_name
    template.category_path = payload.category_path
    template.defaults_json = payload.defaults.model_dump(mode="json", exclude_unset=True)
    template.responsible_person_options_json = [
        option.model_dump(mode="json", exclude_none=True)
        for option in payload.responsible_person_options
    ]
    template.is_active = payload.is_active
    template.updated_at = datetime.now(timezone.utc)
    try:
        db.commit()
    except IntegrityError as exc:
        db.rollback()
        raise HTTPException(status_code=409, detail="A template already exists for this scope") from exc
    db.refresh(template)
    return serialize_compliance_template(template)


def _outbound_compliance_payload(draft: ProductListingDraft) -> dict[str, Any]:
    compliance = draft.compliance_json if isinstance(draft.compliance_json, dict) else {}
    packaging = draft.packaging_json if isinstance(draft.packaging_json, dict) else {}
    dimensions = compliance.get("package_dimensions") or {}
    rule = compliance.get("weight_adjustment") or {}
    length_cm = dimensions.get("length_cm") or packaging.get("length_cm")
    width_cm = dimensions.get("width_cm") or packaging.get("width_cm")
    height_cm = dimensions.get("height_cm") or packaging.get("height_cm")
    base_weight_g = (draft.logistics_json or {}).get("predicted_gross_weight_g")
    if base_weight_g is None and packaging.get("total_weight_kg") is not None:
        base_weight_g = float(packaging["total_weight_kg"]) * 1000
    if base_weight_g is None and packaging.get("sliced_weight_g") is not None:
        base_weight_g = float(packaging["sliced_weight_g"])
    adjustment_mode = rule.get("mode", "none")
    default_adjustment = 1 if adjustment_mode == "multiply" else 0
    adjustment_value = float(rule.get("value", default_adjustment) or 0)
    adjusted_weight_g = base_weight_g
    if adjusted_weight_g is not None:
        if adjustment_mode == "add_grams":
            adjusted_weight_g = float(adjusted_weight_g) + adjustment_value
        elif adjustment_mode == "multiply":
            adjusted_weight_g = float(adjusted_weight_g) * adjustment_value
        elif adjustment_mode == "minimum_grams":
            adjusted_weight_g = max(float(adjusted_weight_g), adjustment_value)
    return {
        "hs_code": compliance.get("hs_code"),
        "declared_name_en": compliance.get("customs_name_en"),
        "declared_name_zh": compliance.get("customs_name_zh"),
        "origin_country": compliance.get("origin_country"),
        "material": compliance.get("material"),
        "package_length_cm": length_cm,
        "package_width_cm": width_cm,
        "package_height_cm": height_cm,
        "shipping_weight_g": round(adjusted_weight_g, 2)
        if adjusted_weight_g is not None
        else None,
        "weight_adjustment": rule or None,
        "eu_responsible_person": compliance.get("eu_responsible_person"),
        "eu_responsible_person_option_id": compliance.get(
            "eu_responsible_person_option_id"
        ),
    }


def _listing_draft_outbound_payload(draft: ProductListingDraft) -> dict[str, Any]:
    return {
        "platform": draft.platform,
        "store_name": draft.store_name,
        "title": draft.title,
        "category_path": draft.category_path,
        "variants": [
            {
                key: value
                for key, value in variant.items()
                if key not in {_SKU_GENERATION_VALUE_KEY, _SKU_GENERATION_SOURCE_KEY}
            }
            for variant in (draft.variants_json or [])
        ],
        "images": draft.images_json,
        "packaging": draft.packaging_json,
        "compliance": draft.compliance_json or {},
        "customs": _outbound_compliance_payload(draft),
    }


def serialize_draft(draft: ProductListingDraft) -> dict:
    description = "\n".join(
        [*draft.selling_points_json, draft.desktop_description, draft.mobile_description]
    )
    serialized_variants = []
    for variant in draft.variants_json or []:
        sku_code = str(variant.get("sku_code") or "").strip()
        generated_value = variant.get(_SKU_GENERATION_VALUE_KEY)
        generated_source = variant.get(_SKU_GENERATION_SOURCE_KEY)
        serialized_variant = {
            key: value
            for key, value in variant.items()
            if key not in {_SKU_GENERATION_VALUE_KEY, _SKU_GENERATION_SOURCE_KEY}
        }
        serialized_variant["sku_code_generated"] = bool(
            sku_code
            and generated_value == sku_code
            and generated_source == _SKU_GENERATION_SOURCE
        )
        serialized_variants.append(serialized_variant)
    return {
        "id": draft.id,
        "platform": draft.platform,
        "store_name": draft.store_name,
        "title": draft.title,
        "title_review": _title_review(draft.title),
        "category_path": draft.category_path,
        "sku_config": draft.sku_config_json or {},
        "compliance_template_id": draft.compliance_template_id,
        "compliance": draft.compliance_json or {},
        "attributes": draft.attributes_json,
        "variants": serialized_variants,
        "images": draft.images_json,
        "packaging": draft.packaging_json,
        "logistics": draft.logistics_json,
        "selling_points": draft.selling_points_json,
        "desktop_description": draft.desktop_description,
        "mobile_description": draft.mobile_description,
        "outbound_payload": _listing_draft_outbound_payload(draft),
        "tbc_warning": "[TBC]" in description.upper(),
        "status": draft.status,
        "platform_push_status": draft.platform_push_status,
        "dianxiaomi_push_status": draft.dianxiaomi_push_status,
        "platform_push_result": draft.platform_push_result_json or {},
        "dianxiaomi_push_result": draft.dianxiaomi_push_result_json or {},
        "created_at": draft.created_at,
        "updated_at": draft.updated_at,
    }


def _apply_payload(
    draft: ProductListingDraft, payload: ListingDraftWrite, db: Session
) -> None:
    values = payload.model_dump(mode="json")
    previous_variants = draft.variants_json or []
    clear_generated_sku_indexes = set(values["clear_generated_sku_indexes"])
    if draft.id is not None:
        if "store_name" not in payload.model_fields_set:
            values["store_name"] = draft.store_name
        if "category_path" not in payload.model_fields_set:
            values["category_path"] = draft.category_path
    draft.platform = values["platform"]
    draft.store_name = values["store_name"]
    draft.sku_config_json = {
        "shop_prefix": values["sku_config"].get("shop_prefix", "")[:64],
        "model_code": values["sku_config"].get("model_code", "")[:64],
    }
    draft.title = values["title"]
    draft.category_path = values["category_path"]
    template_id_was_supplied = "compliance_template_id" in payload.model_fields_set
    template = _resolve_compliance_template(
        db,
        draft.store_name,
        draft.category_path,
        values["compliance_template_id"] if template_id_was_supplied else None,
    )
    draft.compliance_template_id = template.id if template else None
    existing_compliance = (
        draft.compliance_json if isinstance(draft.compliance_json, dict) else {}
    )
    if "compliance" in payload.model_fields_set and payload.compliance is None:
        draft.compliance_json = {}
    else:
        template_defaults = template.defaults_json if template else {}
        compliance = _deep_merge_json(template_defaults, existing_compliance)
        if payload.compliance is not None:
            supplied_compliance = payload.compliance.model_dump(
                mode="json", exclude_unset=True
            )
            compliance = _deep_merge_json(compliance, supplied_compliance)
        draft.compliance_json = compliance
    draft.attributes_json = {key.strip(): value.strip() for key, value in values["attributes"].items() if key.strip()}
    next_variants = []
    for index, variant in enumerate(values["variants"]):
        sku_code = str(variant.get("sku_code") or "").strip()
        previous = previous_variants[index] if index < len(previous_variants) else {}
        previous_code = str(previous.get("sku_code") or "").strip()
        was_persisted_generated = bool(
            sku_code
            and index not in clear_generated_sku_indexes
            and previous_code == sku_code
            and previous.get(_SKU_GENERATION_VALUE_KEY) == previous_code
            and previous.get(_SKU_GENERATION_SOURCE_KEY) == _SKU_GENERATION_SOURCE
        )
        stored_variant = {
            **variant,
            "suggested_price": variant["suggested_price"]
            if variant["price_manual"] and variant["suggested_price"] is not None
            else calculate_suggested_price(variant["supply_cost"]),
        }
        if was_persisted_generated:
            stored_variant[_SKU_GENERATION_VALUE_KEY] = sku_code
            stored_variant[_SKU_GENERATION_SOURCE_KEY] = _SKU_GENERATION_SOURCE
        else:
            stored_variant.pop(_SKU_GENERATION_VALUE_KEY, None)
            stored_variant.pop(_SKU_GENERATION_SOURCE_KEY, None)
        next_variants.append(stored_variant)
    draft.variants_json = next_variants
    draft.images_json = sorted(values["images"], key=lambda image: image["order"])
    draft.packaging_json = values["packaging"]
    draft.logistics_json = calculate_logistics(values["packaging"])
    draft.selling_points_json = [point.strip() for point in values["selling_points"] if point.strip()]
    draft.desktop_description = values["desktop_description"]
    draft.mobile_description = values["mobile_description"]
    draft.status = values["status"]
    draft.updated_at = datetime.now(timezone.utc)


@listing_drafts_router.get("")
def list_listing_drafts(
    limit: int = Query(default=100, ge=1, le=500), db: Session = Depends(get_db)
) -> list[dict]:
    drafts = db.scalars(
        select(ProductListingDraft).order_by(ProductListingDraft.updated_at.desc(), ProductListingDraft.id.desc()).limit(limit)
    )
    return [serialize_draft(draft) for draft in drafts]


@listing_drafts_router.post("", status_code=status.HTTP_201_CREATED)
def create_listing_draft(
    payload: ListingDraftWrite, db: Session = Depends(get_db)
) -> dict:
    draft = ProductListingDraft()
    _apply_payload(draft, payload, db)
    db.add(draft)
    db.commit()
    db.refresh(draft)
    return serialize_draft(draft)


@listing_drafts_router.get("/{draft_id}")
def get_listing_draft(draft_id: int, db: Session = Depends(get_db)) -> dict:
    draft = db.get(ProductListingDraft, draft_id)
    if draft is None:
        raise HTTPException(status_code=404, detail="Listing draft not found")
    return serialize_draft(draft)


def _legacy_listing_image_path(draft_id: int, filename: str) -> Path | None:
    repository_root = Path(__file__).resolve().parents[2]
    legacy_root = (repository_root / "app" / "static" / "uploads" / "listing").resolve()
    draft_directory = (legacy_root / str(draft_id)).resolve()
    if not draft_directory.is_relative_to(legacy_root):
        return None
    candidate = (draft_directory / filename).resolve()
    if candidate.parent != draft_directory or not candidate.is_file():
        return None
    return candidate


@listing_drafts_router.post("/{draft_id}/images", status_code=status.HTTP_201_CREATED)
def upload_listing_image(
    draft_id: int,
    file: UploadFile = File(...),
    db: Session = Depends(get_db),
) -> dict:
    if db.get(ProductListingDraft, draft_id) is None:
        raise HTTPException(status_code=404, detail="Listing draft not found")
    try:
        filename, size, media_type = save_listing_image(draft_id, file)
    except ValueError as error:
        detail = str(error)
        code = 413 if "10 MB or smaller" in detail else 415
        raise HTTPException(status_code=code, detail=detail) from error
    except RuntimeError as error:
        raise HTTPException(
            status_code=500,
            detail="Listing image storage must be configured outside public static assets",
        ) from error
    except OSError as error:
        raise HTTPException(status_code=500, detail="Listing image could not be stored") from error
    return {
        "url": f"/api/erp/listing-drafts/{draft_id}/images/{filename}",
        "filename": filename,
        "size": size,
        "media_type": media_type,
    }


@listing_drafts_router.get("/{draft_id}/images/{filename}", include_in_schema=False)
def get_listing_image(
    draft_id: int, filename: str, db: Session = Depends(get_db)
) -> FileResponse:
    if db.get(ProductListingDraft, draft_id) is None or not LISTING_IMAGE_FILENAME.fullmatch(filename):
        raise HTTPException(status_code=404, detail="Listing image not found")
    try:
        configured_directory = listing_image_directory(draft_id, allow_public_static_read=True)
    except (RuntimeError, ValueError) as error:
        raise HTTPException(status_code=500, detail="Listing image storage path is invalid") from error
    configured_path = (configured_directory / filename).resolve()
    path = (
        configured_path
        if configured_path.parent == configured_directory and configured_path.is_file()
        else _legacy_listing_image_path(draft_id, filename)
    )
    if path is None:
        raise HTTPException(status_code=404, detail="Listing image not found")
    return FileResponse(
        path,
        headers={"X-Content-Type-Options": "nosniff", "Cache-Control": "private, no-store"},
    )


@listing_drafts_router.put("/{draft_id}")
def update_listing_draft(
    draft_id: int, payload: ListingDraftWrite, db: Session = Depends(get_db)
) -> dict:
    draft = db.get(ProductListingDraft, draft_id)
    if draft is None:
        raise HTTPException(status_code=404, detail="Listing draft not found")
    _apply_payload(draft, payload, db)
    db.commit()
    db.refresh(draft)
    return serialize_draft(draft)


@listing_drafts_router.post("/{draft_id}/generate-skus")
def generate_listing_skus(draft_id: int, db: Session = Depends(get_db)) -> dict:
    draft = db.get(ProductListingDraft, draft_id)
    if draft is None:
        raise HTTPException(status_code=404, detail="Listing draft not found")
    config = draft.sku_config_json or {}
    next_variants = [dict(variant) for variant in (draft.variants_json or [])]
    generated_count = 0
    errors: list[str] = []
    for index, variant in enumerate(next_variants, start=1):
        sku_code = str(variant.get("sku_code") or "").strip()
        has_generated_provenance = bool(
            sku_code
            and variant.get(_SKU_GENERATION_VALUE_KEY) == sku_code
            and variant.get(_SKU_GENERATION_SOURCE_KEY) == _SKU_GENERATION_SOURCE
        )
        is_active = bool(
            variant.get("variant_name")
            or variant.get("sku_fragment")
            or sku_code
            or variant.get("image_url")
            or float(variant.get("supply_cost") or 0) > 0
            or int(variant.get("stock") or 0) > 0
            or variant.get("price_manual")
        )
        if not is_active:
            continue
        if not sku_code or has_generated_provenance:
            generated_sku = _expected_generated_sku(config, variant)
            if not generated_sku:
                errors.append(f"Variant {index} is missing shop prefix, model code, or specification fragment")
                continue
            if len(generated_sku) > 128:
                errors.append(f"Generated SKU for variant {index} exceeds 128 characters")
                continue
            variant["sku_code"] = generated_sku
            variant[_SKU_GENERATION_VALUE_KEY] = generated_sku
            variant[_SKU_GENERATION_SOURCE_KEY] = _SKU_GENERATION_SOURCE
            generated_count += 1
        else:
            variant.pop(_SKU_GENERATION_VALUE_KEY, None)
            variant.pop(_SKU_GENERATION_SOURCE_KEY, None)
    seen: dict[str, int] = {}
    for index, variant in enumerate(next_variants, start=1):
        sku_code = str(variant.get("sku_code") or "").strip()
        if not sku_code:
            continue
        normalized = normalize_sku_code(sku_code)
        if not normalized:
            errors.append(f"Variant {index} SKU normalizes to an empty value")
        elif normalized in seen:
            errors.append(
                f"Duplicate normalized SKU in variants {seen[normalized]} and {index}: {normalized}"
            )
        else:
            seen[normalized] = index
    if errors:
        raise HTTPException(status_code=422, detail="; ".join(errors))
    draft.variants_json = next_variants
    draft.updated_at = datetime.now(timezone.utc)
    db.commit()
    db.refresh(draft)
    result = serialize_draft(draft)
    result["sku_generation"] = {"updated": generated_count}
    return result


@listing_drafts_router.post("/{draft_id}/push/platform-draft")
def push_to_platform_draft_box(draft_id: int, db: Session = Depends(get_db)) -> dict:
    if db.get(ProductListingDraft, draft_id) is None:
        raise HTTPException(status_code=404, detail="Listing draft not found")
    raise HTTPException(
        status_code=status.HTTP_501_NOT_IMPLEMENTED,
        detail="Platform draft submission is reserved; no listing API is called.",
    )


@listing_drafts_router.post("/{draft_id}/push/dianxiaomi-collection")
def push_to_dianxiaomi_collection(draft_id: int, db: Session = Depends(get_db)) -> dict:
    draft = db.get(ProductListingDraft, draft_id)
    if draft is None:
        raise HTTPException(status_code=404, detail="Listing draft not found")
    settings = get_settings()
    snapshot = dianxiaomi_listing_payload(draft)
    snapshot_key = listing_payload_idempotency_key(snapshot)
    bridge_payload = None
    pending_reason = "Dianxiaomi listing bridge is not configured; saved as a pending handoff."
    if settings.dianxiaomi_listing_api_url and settings.dianxiaomi_listing_api_token:
        try:
            bridge_payload = dianxiaomi_bridge_payload(draft, base_url=settings.base_url)
        except ListingPushError as error:
            if error.status in {"pending", "not_configured"}:
                pending_reason = str(error)
            else:
                draft.dianxiaomi_push_status = error.status
                draft.dianxiaomi_push_result_json = {"message": str(error)}
                db.commit()
                raise HTTPException(status_code=error.status_code, detail=str(error)) from error
    if bridge_payload is not None:
        idempotency_key = listing_payload_idempotency_key(bridge_payload)
        try:
            result = push_to_dianxiaomi(
                draft, base_url=settings.base_url, idempotency_key=idempotency_key
            )
        except ListingPushError as error:
            if error.status in {"pending", "not_configured"}:
                pending_reason = str(error)
                bridge_payload = None
            else:
                draft.dianxiaomi_push_status = error.status
                draft.dianxiaomi_push_result_json = {
                    "idempotency_key": idempotency_key,
                    "target": bridge_payload["target"],
                    "message": str(error),
                }
                db.commit()
                raise HTTPException(status_code=error.status_code, detail=str(error)) from error
        else:
            draft.dianxiaomi_push_status = result["status"]
            draft.dianxiaomi_push_result_json = {
                "external_id": result.get("external_id"),
                "idempotency_key": idempotency_key,
                "target": result["target"],
                "message": (
                    "Dianxiaomi confirmed a saved collection or pending draft."
                    if result["status"] == "saved"
                    else "Dianxiaomi acknowledged a save-only handoff; completion remains pending."
                ),
            }
            db.commit()
            return {
                "status": draft.dianxiaomi_push_status,
                "target": result["target"],
                "external_id": result.get("external_id"),
                "idempotency_key": idempotency_key,
                "message": draft.dianxiaomi_push_result_json["message"],
            }

    handoff = db.scalar(
        select(ListingDianxiaomiHandoff).where(
            ListingDianxiaomiHandoff.idempotency_key == snapshot_key
        )
    )
    if handoff is None:
        handoff = ListingDianxiaomiHandoff(
            draft_id=draft.id,
            target=snapshot["target"],
            idempotency_key=snapshot_key,
            payload_json=snapshot,
            status="PENDING",
            error_message=pending_reason,
        )
        db.add(handoff)
        try:
            db.commit()
        except IntegrityError:
            db.rollback()
            handoff = db.scalar(
                select(ListingDianxiaomiHandoff).where(
                    ListingDianxiaomiHandoff.idempotency_key == snapshot_key
                )
            )
            if handoff is None:
                raise
    if handoff.status in {"FAILED", "CANCELED"}:
        handoff.status = "PENDING"
        handoff.worker_id = None
        handoff.external_id = None
        handoff.error_message = None
        handoff.claimed_at = None
        handoff.completed_at = None
    status_value = {
        "PENDING": "pending",
        "CLAIMED": "pending",
        "SUCCEEDED": "saved",
        "FAILED": "failed",
        "CANCELED": "canceled",
    }[handoff.status]
    status_message = {
        "pending": pending_reason,
        "saved": "Dianxiaomi consumer confirmed a save to collection or pending draft.",
        "failed": "The Dianxiaomi worker reported a failed handoff.",
        "canceled": "The Dianxiaomi handoff was canceled.",
    }[status_value]
    draft.dianxiaomi_push_status = status_value
    draft.dianxiaomi_push_result_json = {
        "handoff_id": handoff.id,
        "idempotency_key": handoff.idempotency_key,
        "target": handoff.target,
        "external_id": handoff.external_id,
        "message": handoff.error_message or status_message,
    }
    db.commit()
    return {
        "status": status_value,
        "target": handoff.target,
        "handoff_id": handoff.id,
        "idempotency_key": handoff.idempotency_key,
        "external_id": handoff.external_id,
        "message": handoff.error_message or status_message,
    }


# Mount listing drafts and online listings on router
router.include_router(listing_drafts_router)
router.include_router(online_listings_router)


# ---------------------------------------------------------------------------
# Commodity Products, Stocks & Procurement APIs
# ---------------------------------------------------------------------------


class QuickAdjustInput(BaseModel):
    new_quantity: int = Field(ge=0)
    remarks: str = Field(min_length=1, max_length=500)


class LocationInput(BaseModel):
    location: str = Field(max_length=64)


class InventoryAdjustmentInput(BaseModel):
    new_quantity: int = Field(ge=0)
    remarks: str = Field(min_length=1, max_length=500)


class InventoryLocationInput(BaseModel):
    location: str = Field(default="", max_length=64)


class InventoryNoteInput(BaseModel):
    remarks: str = Field(min_length=1, max_length=500)


class StockCreateInput(BaseModel):
    product_id: int = Field(gt=0)
    sku: str = Field(min_length=1, max_length=128)
    specification: str | None = Field(default=None, max_length=255)
    on_hand: int = Field(default=0, ge=0)
    reserved: int = Field(default=0, ge=0)
    incoming: int = Field(default=0, ge=0)
    reorder_threshold: int = Field(default=5, ge=0)
    location: str | None = Field(default=None, max_length=64)


def _decimal_value(value: Any, field: str) -> Decimal | None:
    if value is None or value == "":
        return None
    try:
        amount = Decimal(str(value))
    except (InvalidOperation, ValueError) as exc:
        raise HTTPException(status_code=422, detail=f"{field} must be a number") from exc
    if not amount.is_finite() or amount < 0:
        raise HTTPException(status_code=422, detail=f"{field} must be a non-negative number")
    return amount.quantize(Decimal("0.01"))


async def _read_update_payload(request: Request) -> dict[str, Any]:
    content_type = request.headers.get("content-type", "").lower()
    if "application/json" in content_type:
        try:
            payload = await request.json()
        except ValueError as exc:
            raise HTTPException(status_code=400, detail="invalid JSON body") from exc
        if not isinstance(payload, dict):
            raise HTTPException(status_code=422, detail="request body must be an object")
        return payload
    body = await request.body()
    if "application/x-www-form-urlencoded" in content_type:
        decoded = parse_qs(body.decode("utf-8"), keep_blank_values=True)
        return {key: values[-1] for key, values in decoded.items()}
    if "multipart/form-data" in content_type:
        try:
            form = await request.form()
        except AssertionError as exc:
            raise HTTPException(
                status_code=415,
                detail="multipart forms require python-multipart; use JSON or URL-encoded form data",
            ) from exc
        return dict(form)
    if not body:
        return {}
    raise HTTPException(status_code=415, detail="use JSON or URL-encoded form data")


@router.get("/products")
def erp_products(
    keyword: str | None = Query(default=None, max_length=255),
    sku: str | None = Query(default=None, max_length=128),
    product_type: str | None = Query(default=None, pattern="^(SINGLE|BUNDLE)$"),
    filament_type: str | None = Query(default=None, max_length=128),
    limit: int = Query(default=250, ge=1, le=500),
    offset: int = Query(default=0, ge=0),
    db: Session = Depends(get_db),
) -> list[dict[str, object]]:
    products = search_commodity_products(
        db,
        keyword=keyword,
        sku=sku,
        product_type=product_type,
        filament_type=filament_type,
    )
    return [_product_read(product) for product in products[offset : offset + limit]]


@router.post("/products/{product_id}/update")
async def update_product_listing(
    product_id: int, request: Request, db: Session = Depends(get_db)
) -> dict[str, Any]:
    product = db.get(Product, product_id)
    if product is None:
        raise HTTPException(status_code=404, detail="product not found")
    payload = await _read_update_payload(request)
    draft = db.scalar(
        select(ProductListingDraft).where(ProductListingDraft.product_id == product_id)
    )
    is_new_draft = draft is None
    if draft is None:
        draft = ProductListingDraft(product_id=product_id, status="DRAFT")
        db.add(draft)

    requested_store = payload.get("store_name")
    if isinstance(requested_store, str):
        draft.store_name = requested_store.strip()
    elif is_new_draft:
        draft.store_name = product.store.name if product.store else ""
    requested_category = payload.get("category_path")
    if isinstance(requested_category, str):
        draft.category_path = requested_category.strip()

    template_id_supplied = "compliance_template_id" in payload
    template_id = payload.get("compliance_template_id") if template_id_supplied else None
    if template_id_supplied and template_id is not None:
        try:
            template_id = int(template_id)
        except (TypeError, ValueError) as exc:
            raise HTTPException(status_code=422, detail="invalid compliance_template_id") from exc
    template = (
        _resolve_compliance_template(
            db, draft.store_name, draft.category_path, template_id=template_id
        )
        if not template_id_supplied or template_id is not None
        else None
    )
    draft.compliance_template_id = template.id if template else None
    compliance_updates: dict[str, Any] = {}
    if "compliance" in payload:
        if payload["compliance"] is None:
            draft.compliance_json = {}
        else:
            try:
                compliance_input = ListingComplianceInput.model_validate(payload["compliance"])
            except ValidationError as exc:
                raise HTTPException(status_code=422, detail=exc.errors()) from exc
            compliance_updates = compliance_input.model_dump(mode="json", exclude_unset=True)

    text_fields = {"optimized_title", "selling_points", "description", "faq"}
    numeric_fields = {
        "filament_grams", "length_mm", "width_mm", "height_mm", "purchase_cost", "shipment_weight_g"
    }
    allowed = text_fields | numeric_fields | {"material", "carton_name"}
    for field, value in payload.items():
        if field not in allowed:
            continue
        if field in text_fields:
            setattr(draft, field, str(value).strip() if value not in (None, "") else None)
        elif field in numeric_fields:
            setattr(draft, field, _decimal_value(value, field))
        elif field == "material":
            material = str(value).strip().upper() if value not in (None, "") else None
            if material not in (None, "PLA", "PETG"):
                raise HTTPException(status_code=422, detail="material must be PLA or PETG")
            draft.material = material
            if material is not None:
                compliance_updates["material"] = material
        else:
            draft.carton_name = str(value).strip()[:64] if value not in (None, "") else None
    if "compliance" not in payload or payload.get("compliance") is not None:
        defaults = template.defaults_json if template else {}
        compliance = _deep_merge_json(
            defaults,
            draft.compliance_json if isinstance(draft.compliance_json, dict) else {},
        )
        draft.compliance_json = _deep_merge_json(compliance, compliance_updates)
    draft.status = "DRAFT"
    draft.updated_at = datetime.now(timezone.utc)
    db.commit()
    db.refresh(draft)
    return {
        "id": draft.id,
        "product_id": draft.product_id,
        "optimized_title": draft.optimized_title,
        "selling_points": draft.selling_points,
        "description": draft.description,
        "faq": draft.faq,
        "material": draft.material,
        "filament_grams": float(draft.filament_grams) if draft.filament_grams is not None else None,
        "length_mm": float(draft.length_mm) if draft.length_mm is not None else None,
        "width_mm": float(draft.width_mm) if draft.width_mm is not None else None,
        "height_mm": float(draft.height_mm) if draft.height_mm is not None else None,
        "purchase_cost": float(draft.purchase_cost) if draft.purchase_cost is not None else None,
        "carton_name": draft.carton_name,
        "shipment_weight_g": float(draft.shipment_weight_g) if draft.shipment_weight_g is not None else None,
        "compliance_template_id": draft.compliance_template_id,
        "compliance": draft.compliance_json or {},
        "outbound_payload": {
            "compliance": draft.compliance_json or {},
            "customs": _outbound_compliance_payload(draft),
        },
        "status": draft.status,
        "updated_at": draft.updated_at,
    }


@router.get("/inventory/workbench")
def inventory_workbench(
    warehouse_id: int | None = Query(default=None, ge=1),
    zone: Literal["all", "picking", "defective"] = "all",
    category: Literal["all", "uncategorized"] = "all",
    search_field: Literal["sku", "code", "name", "shelf", "identifier", "remarks"] = "sku",
    keyword: str | None = Query(default=None, max_length=512),
    match_mode: Literal["fuzzy", "exact"] = "fuzzy",
    product_type: Literal["all", "single", "bundle", "processing", "multi_variant"] = "all",
    product_status: Literal["all", "selling", "hot", "new", "slow", "clearance", "stopped"] = "all",
    sort: Literal["created", "updated", "sku", "unshipped", "available", "total", "price", "value", "incoming", "shelf"] = "created",
    sort_order: Literal["asc", "desc"] = "desc",
    min_available: int | None = Query(default=None, ge=0),
    max_available: int | None = Query(default=None, ge=0),
    min_total: int | None = Query(default=None, ge=0),
    max_total: int | None = Query(default=None, ge=0),
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=100, ge=1, le=100),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    """Query the dense inventory workbench from the canonical warehouse stock tables."""
    warehouses = list(db.scalars(select(Warehouse).order_by(Warehouse.id)))
    if warehouse_id is not None:
        selected_warehouse = next((item for item in warehouses if item.id == warehouse_id), None)
        if selected_warehouse is None:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="warehouse not found")
    else:
        selected_warehouse = next((item for item in warehouses if item.is_default), None)
        selected_warehouse = selected_warehouse or (warehouses[0] if warehouses else None)

    warehouse_condition = (
        InventoryStock.warehouse_id == selected_warehouse.id if selected_warehouse else False
    )
    summary_statement = select(
        func.count(InventoryStock.id),
        func.coalesce(func.sum(InventoryStock.total_quantity), 0),
        func.coalesce(func.sum(InventoryStock.available_quantity), 0),
        func.coalesce(func.sum(InventoryStock.total_quantity * CommodityProduct.cost_price), 0),
    ).select_from(InventoryStock).join(CommodityProduct, CommodityProduct.id == InventoryStock.product_id)
    if selected_warehouse:
        summary_statement = summary_statement.where(warehouse_condition)
    else:
        summary_statement = summary_statement.where(False)
    stock_count, total_quantity, available_quantity, total_value = db.execute(summary_statement).one()

    defective_count_statement = (
        select(func.count(InventoryStock.id))
        .select_from(InventoryStock)
        .join(WarehouseLocation, WarehouseLocation.id == InventoryStock.location_id)
        .where(warehouse_condition, WarehouseLocation.zone_name.ilike("%次品%"))
    )
    defective_count = int(db.scalar(defective_count_statement) or 0) if selected_warehouse else 0
    picking_count_statement = (
        select(func.count(InventoryStock.id))
        .select_from(InventoryStock)
        .outerjoin(WarehouseLocation, WarehouseLocation.id == InventoryStock.location_id)
        .where(
            warehouse_condition,
            or_(WarehouseLocation.zone_name.ilike("%拣货%"), WarehouseLocation.zone_name.is_(None)),
        )
    )
    picking_count = int(db.scalar(picking_count_statement) or 0) if selected_warehouse else 0
    stock_count = int(stock_count or 0)
    type_count_statement = (
        select(CommodityProduct.product_type, func.count(InventoryStock.id))
        .select_from(InventoryStock)
        .join(CommodityProduct, CommodityProduct.id == InventoryStock.product_id)
        .where(warehouse_condition)
        .group_by(CommodityProduct.product_type)
    )
    type_counts = {str(kind): int(count) for kind, count in db.execute(type_count_statement)} if selected_warehouse else {}

    conditions = [warehouse_condition] if selected_warehouse else [False]
    if zone == "defective":
        conditions.append(WarehouseLocation.zone_name.ilike("%次品%"))
    elif zone == "picking":
        conditions.append(
            or_(WarehouseLocation.zone_name.ilike("%拣货%"), WarehouseLocation.zone_name.is_(None))
        )
    if product_type == "single":
        conditions.append(CommodityProduct.product_type == "SINGLE")
    elif product_type == "bundle":
        conditions.append(CommodityProduct.product_type == "BUNDLE")
    elif product_type in {"processing", "multi_variant"}:
        # These SKU classes are not represented in the current commodity product schema.
        conditions.append(CommodityProduct.product_type == "__UNSUPPORTED__")
    if product_status == "selling":
        conditions.append(InventoryStock.available_quantity > 0)
    elif product_status != "all":
        # Sales velocity and listing lifecycle fields are not present in the inventory catalog.
        conditions.append(CommodityProduct.product_type == "__UNSUPPORTED__")
    if min_available is not None:
        conditions.append(InventoryStock.available_quantity >= min_available)
    if max_available is not None:
        conditions.append(InventoryStock.available_quantity <= max_available)
    if min_total is not None:
        conditions.append(InventoryStock.total_quantity >= min_total)
    if max_total is not None:
        conditions.append(InventoryStock.total_quantity <= max_total)

    tokens = [token for token in re.split(r"[,\s，；;]+", (keyword or "").strip()) if token][:30]
    if tokens:
        matches = []
        for token in tokens:
            value = token if match_mode == "exact" else f"%{token}%"
            if search_field == "name":
                matches.extend(
                    [CommodityProduct.name_zh.ilike(value), CommodityProduct.name_en.ilike(value)]
                    if match_mode == "fuzzy"
                    else [CommodityProduct.name_zh == value, CommodityProduct.name_en == value]
                )
            elif search_field == "code":
                matches.append(cast(CommodityProduct.id, String).ilike(value))
            elif search_field == "shelf":
                matches.extend(
                    [WarehouseLocation.shelf_code.ilike(value), WarehouseLocation.zone_name.ilike(value)]
                    if match_mode == "fuzzy"
                    else [WarehouseLocation.shelf_code == value, WarehouseLocation.zone_name == value]
                )
            elif search_field == "remarks":
                matches.append(
                    InventoryStock.remarks.ilike(value)
                    if match_mode == "fuzzy"
                    else InventoryStock.remarks == value
                )
            else:
                field = CommodityProduct.sku
                matches.append(
                    field.ilike(value)
                    if match_mode == "fuzzy"
                    else func.lower(field) == token.lower()
                )
        conditions.append(or_(*matches))

    count_query = (
        select(func.count(InventoryStock.id))
        .select_from(InventoryStock)
        .join(CommodityProduct, CommodityProduct.id == InventoryStock.product_id)
        .outerjoin(WarehouseLocation, WarehouseLocation.id == InventoryStock.location_id)
        .where(*conditions)
    )
    filtered_total = int(db.scalar(count_query) or 0)
    order_columns = {
        "created": CommodityProduct.created_at,
        "updated": InventoryStock.updated_at,
        "sku": CommodityProduct.sku,
        "unshipped": InventoryStock.reserved_quantity,
        "available": InventoryStock.available_quantity,
        "total": InventoryStock.total_quantity,
        "price": CommodityProduct.cost_price,
        "value": CommodityProduct.cost_price * InventoryStock.total_quantity,
        "incoming": InventoryStock.in_transit_quantity,
        "shelf": WarehouseLocation.shelf_code,
    }
    order_column = order_columns[sort]
    order_expression = order_column.asc() if sort_order == "asc" else order_column.desc()
    rows = list(
        db.scalars(
            select(InventoryStock)
            .join(CommodityProduct, CommodityProduct.id == InventoryStock.product_id)
            .outerjoin(WarehouseLocation, WarehouseLocation.id == InventoryStock.location_id)
            .options(
                joinedload(InventoryStock.product),
                joinedload(InventoryStock.warehouse),
                joinedload(InventoryStock.location),
            )
            .where(*conditions)
            .order_by(order_expression, InventoryStock.id.asc())
            .offset((page - 1) * page_size)
            .limit(page_size)
        ).unique()
    )
    items = []
    for stock in rows:
        product = stock.product
        image_url = product_image_url(product.gallery_json)
        items.append(
            {
                "id": stock.id,
                "warehouse_id": stock.warehouse_id,
                "warehouse_name": stock.warehouse.name,
                "product_id": product.id,
                "sku": product.sku,
                "name_zh": product.name_zh,
                "name_en": product.name_en,
                "product_type": product.product_type,
                "image_url": image_url,
                "location": stock.location.shelf_code if stock.location else None,
                "zone_name": stock.location.zone_name if stock.location else None,
                "safety_stock": stock.safety_stock_min,
                "in_transit": stock.in_transit_quantity,
                "unshipped": stock.reserved_quantity,
                "reserved": stock.reserved_quantity,
                "available": stock.available_quantity,
                "total": stock.total_quantity,
                "sales": {"3": 0, "7": 0, "15": 0, "30": 0},
                "unit_price": str(product.cost_price),
                "total_price": str(product.cost_price * stock.total_quantity),
                "created_at": product.created_at.isoformat() if product.created_at else None,
                "updated_at": stock.updated_at.isoformat() if stock.updated_at else None,
                "on_sale": stock.available_quantity > 0,
            }
        )
    return {
        "items": items,
        "warehouses": [
            {"id": item.id, "code": item.code, "name": item.name, "is_default": item.is_default}
            for item in warehouses
        ],
        "selected_warehouse_id": selected_warehouse.id if selected_warehouse else None,
        "summary": {
            "stock_count": stock_count,
            "total_quantity": int(total_quantity or 0),
            "available_quantity": int(available_quantity or 0),
            "total_value": str(total_value or Decimal("0")),
        },
        "zone_counts": {
            "picking": picking_count,
            "defective": defective_count,
            "all": stock_count,
        },
        "type_counts": {"single": type_counts.get("SINGLE", 0), "bundle": type_counts.get("BUNDLE", 0)},
        "category_counts": {"all": stock_count, "uncategorized": stock_count},
        "total": filtered_total,
        "page": page,
        "page_size": page_size,
        "capabilities": {"product_status": False, "sales_metrics": False, "categories": False},
    }


@router.post("/inventory/stocks/{stock_id}/adjust")
def adjust_inventory_stock(
    stock_id: int, payload: InventoryAdjustmentInput, db: Session = Depends(get_db)
) -> dict[str, object]:
    stock = db.get(InventoryStock, stock_id)
    if stock is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="stock not found")
    if payload.new_quantity < stock.reserved_quantity:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="physical quantity cannot be lower than reserved quantity",
        )
    delta = payload.new_quantity - stock.total_quantity
    if delta:
        try:
            adjust_stock(
                db,
                warehouse_id=stock.warehouse_id,
                product_id=stock.product_id,
                quantity_change=delta,
                remarks=payload.remarks.strip(),
            )
        except ValueError as exc:
            db.rollback()
            raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc)) from exc
    db.commit()
    db.refresh(stock)
    result = _stock_read(stock)
    result["location"] = stock.location.shelf_code if stock.location else None
    return result


@router.post("/inventory/stocks/{stock_id}/location")
def update_inventory_location(
    stock_id: int, payload: InventoryLocationInput, db: Session = Depends(get_db)
) -> dict[str, object]:
    stock = db.get(InventoryStock, stock_id)
    if stock is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="stock not found")
    shelf_code = payload.location.strip()
    if not shelf_code:
        stock.location_id = None
    else:
        location = db.scalar(
            select(WarehouseLocation).where(
                WarehouseLocation.warehouse_id == stock.warehouse_id,
                WarehouseLocation.shelf_code == shelf_code,
            )
        )
        if location is None:
            location = WarehouseLocation(
                warehouse_id=stock.warehouse_id,
                zone_name="拣货区",
                shelf_code=shelf_code,
            )
            db.add(location)
            db.flush()
        stock.location_id = location.id
    db.commit()
    db.refresh(stock)
    result = _stock_read(stock)
    result["location"] = stock.location.shelf_code if stock.location else None
    return result


@router.post("/inventory/stocks/{stock_id}/note")
def add_inventory_note(
    stock_id: int, payload: InventoryNoteInput, db: Session = Depends(get_db)
) -> dict[str, object]:
    stock = db.get(InventoryStock, stock_id)
    if stock is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="stock not found")
    stock.remarks = payload.remarks.strip()
    db.commit()
    db.refresh(stock)
    return {"stock_id": stock.id, "remarks": stock.remarks}


@router.get("/stocks")
def erp_stocks(
    warehouse_id: int | None = Query(default=None, ge=1),
    low_stock_only: bool = False,
    keyword: str | None = Query(default=None, max_length=255),
    limit: int = Query(default=250, ge=1, le=500),
    offset: int = Query(default=0, ge=0),
    db: Session = Depends(get_db),
) -> list[dict[str, object]]:
    selected_warehouse = _selected_warehouse_id(db, warehouse_id)
    statement = select(InventoryStock).options(
        joinedload(InventoryStock.product), joinedload(InventoryStock.warehouse)
    )
    if selected_warehouse is not None:
        statement = statement.where(InventoryStock.warehouse_id == selected_warehouse)
    if low_stock_only:
        statement = statement.where(
            InventoryStock.available_quantity <= InventoryStock.safety_stock_min
        )
    if keyword:
        pattern = f"%{keyword.strip()}%"
        statement = statement.join(InventoryStock.product).where(
            CommodityProduct.sku.ilike(pattern)
            | CommodityProduct.name_zh.ilike(pattern)
            | CommodityProduct.name_en.ilike(pattern)
        )
    rows = db.scalars(
        statement.order_by(InventoryStock.available_quantity, InventoryStock.id)
        .offset(offset)
        .limit(limit)
    ).unique()
    return [_stock_read(stock) for stock in rows]


@router.get("/stocks/summary")
def erp_stock_summary(
    warehouse_id: int | None = Query(default=None, ge=1),
    db: Session = Depends(get_db),
) -> dict[str, object]:
    selected_warehouse = _selected_warehouse_id(db, warehouse_id)
    statement = select(
        func.coalesce(func.sum(InventoryStock.total_quantity), 0),
        func.coalesce(func.sum(InventoryStock.available_quantity), 0),
        func.coalesce(func.sum(InventoryStock.reserved_quantity), 0),
        func.coalesce(func.sum(InventoryStock.in_transit_quantity), 0),
        func.coalesce(
            func.sum(InventoryStock.total_quantity * CommodityProduct.cost_price), 0
        ),
    ).join(CommodityProduct, CommodityProduct.id == InventoryStock.product_id)
    if selected_warehouse is not None:
        statement = statement.where(InventoryStock.warehouse_id == selected_warehouse)
    total, available, reserved, in_transit, total_value = db.execute(statement).one()
    return {
        "warehouse_id": selected_warehouse,
        "total_quantity": int(total),
        "available_quantity": int(available),
        "reserved_quantity": int(reserved),
        "in_transit_quantity": int(in_transit),
        "total_value": Decimal(total_value or 0),
        "currency": "CNY",
    }


@router.post("/stocks", status_code=status.HTTP_201_CREATED)
def create_stock(payload: StockCreateInput, db: Session = Depends(get_db)) -> dict[str, Any]:
    if db.get(Product, payload.product_id) is None:
        raise HTTPException(status_code=404, detail="product not found")
    if db.scalar(
        select(ErpStock).where(
            ErpStock.product_id == payload.product_id, ErpStock.sku == payload.sku.strip()
        )
    ):
        raise HTTPException(status_code=409, detail="SKU already exists for this product")
    stock = ErpStock(
        product_id=payload.product_id,
        sku=payload.sku.strip(),
        specification=payload.specification,
        on_hand=payload.on_hand,
        reserved=payload.reserved,
        incoming=payload.incoming,
        reorder_threshold=payload.reorder_threshold,
        location=payload.location.strip() if payload.location else None,
    )
    db.add(stock)
    db.commit()
    db.refresh(stock)
    return serialize_stock(stock)


@router.post("/stocks/{stock_id}/quick-adjust")
def quick_adjust_stock(
    stock_id: int, payload: QuickAdjustInput, db: Session = Depends(get_db)
) -> dict[str, Any]:
    stock = db.scalar(select(ErpStock).where(ErpStock.id == stock_id).with_for_update())
    if stock is None:
        raise HTTPException(status_code=404, detail="stock not found")
    remarks = payload.remarks.strip()
    if not remarks:
        raise HTTPException(status_code=422, detail="remarks must not be blank")
    before = stock.on_hand
    stock.on_hand = payload.new_quantity
    stock.updated_at = datetime.now(timezone.utc)
    db.add(
        ErpStockTransaction(
            stock_id=stock.id,
            transaction_type="COUNT_ADJUSTMENT",
            quantity_change=payload.new_quantity - before,
            quantity_before=before,
            quantity_after=payload.new_quantity,
            remarks=remarks,
        )
    )
    db.commit()
    db.refresh(stock)
    return serialize_stock(stock)


@router.post("/stocks/{stock_id}/location")
def update_stock_location(
    stock_id: int, payload: LocationInput, db: Session = Depends(get_db)
) -> dict[str, Any]:
    stock = db.get(ErpStock, stock_id)
    if stock is None:
        raise HTTPException(status_code=404, detail="stock not found")
    stock.location = payload.location.strip() or None
    stock.updated_at = datetime.now(timezone.utc)
    db.commit()
    return serialize_stock(stock)


@router.get("/stocks/{stock_id}/transactions")
def get_stock_transactions(stock_id: int, db: Session = Depends(get_db)) -> dict[str, Any]:
    if db.get(ErpStock, stock_id) is None:
        raise HTTPException(status_code=404, detail="stock not found")
    transactions = list(
        db.scalars(
            select(ErpStockTransaction)
            .where(ErpStockTransaction.stock_id == stock_id)
            .order_by(ErpStockTransaction.created_at.desc(), ErpStockTransaction.id.desc())
            .limit(200)
        )
    )
    return {"stock_id": stock_id, "transactions": [serialize_transaction(item) for item in transactions]}


def serialize_stock(stock: ErpStock) -> dict[str, Any]:
    return {
        "id": stock.id,
        "product_id": stock.product_id,
        "sku": stock.sku,
        "specification": stock.specification,
        "on_hand": stock.on_hand,
        "reserved": stock.reserved,
        "available": max(0, stock.on_hand - stock.reserved),
        "incoming": stock.incoming,
        "reorder_threshold": stock.reorder_threshold,
        "location": stock.location,
        "updated_at": stock.updated_at,
    }


def serialize_transaction(transaction: ErpStockTransaction) -> dict[str, Any]:
    return {
        "id": transaction.id,
        "transaction_type": transaction.transaction_type,
        "quantity_change": transaction.quantity_change,
        "quantity_before": transaction.quantity_before,
        "quantity_after": transaction.quantity_after,
        "remarks": transaction.remarks,
        "created_at": transaction.created_at,
    }


@router.get("/transactions")
def erp_transactions(
    warehouse_id: int | None = Query(default=None, ge=1),
    product_id: int | None = Query(default=None, ge=1),
    limit: int = Query(default=250, ge=1, le=500),
    offset: int = Query(default=0, ge=0),
    db: Session = Depends(get_db),
) -> list[dict[str, object]]:
    selected_warehouse = _selected_warehouse_id(db, warehouse_id)
    statement = select(InventoryTransaction).options(
        joinedload(InventoryTransaction.product), joinedload(InventoryTransaction.warehouse)
    )
    if selected_warehouse is not None:
        statement = statement.where(InventoryTransaction.warehouse_id == selected_warehouse)
    if product_id is not None:
        statement = statement.where(InventoryTransaction.product_id == product_id)
    rows = db.scalars(
        statement.order_by(InventoryTransaction.created_at.desc(), InventoryTransaction.id.desc())
        .offset(offset)
        .limit(limit)
    ).unique()
    return [_transaction_read(row) for row in rows]


@router.get("/procurement/orders")
def erp_procurement_orders(
    status_filter: str | None = Query(default=None, alias="status", max_length=32),
    limit: int = Query(default=250, ge=1, le=500),
    offset: int = Query(default=0, ge=0),
    db: Session = Depends(get_db),
) -> list[dict[str, object]]:
    statement = select(PurchasingOrder).options(
        joinedload(PurchasingOrder.target_warehouse),
        selectinload(PurchasingOrder.items).joinedload(PurchasingOrderItem.product),
    )
    if status_filter:
        statement = statement.where(PurchasingOrder.status == status_filter)
    orders = db.scalars(
        statement.order_by(PurchasingOrder.created_at.desc(), PurchasingOrder.id.desc())
        .offset(offset)
        .limit(limit)
    ).all()
    return [_order_read(order) for order in orders]


@router.post("/procurement/orders/{po_id}/receive")
def erp_receive_procurement_order(po_id: int, db: Session = Depends(get_db)) -> dict[str, object]:
    try:
        order = receive_purchasing_order(db, po_id=po_id)
        db.commit()
    except LookupError as exc:
        db.rollback()
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
    except ValueError as exc:
        db.rollback()
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc)) from exc
    except Exception:
        db.rollback()
        raise
    db.refresh(order)
    return {"ok": True, "order": _order_read(order)}


def _selected_warehouse_id(db: Session, warehouse_id: int | None) -> int | None:
    if warehouse_id is not None:
        warehouse = db.get(Warehouse, warehouse_id)
        if warehouse is None:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="warehouse not found")
        return warehouse.id
    return db.scalar(
        select(Warehouse.id).where(Warehouse.is_default.is_(True)).order_by(Warehouse.id).limit(1)
    )


def _product_read(product: CommodityProduct) -> dict[str, object]:
    return {
        "id": product.id,
        "sku": product.sku,
        "name_zh": product.name_zh,
        "name_en": product.name_en,
        "product_type": product.product_type,
        "cost_price": product.cost_price,
        "length_mm": product.length_mm,
        "width_mm": product.width_mm,
        "height_mm": product.height_mm,
        "net_weight_g": product.net_weight_g,
        "filament_type": product.filament_type,
        "sliced_weight_g": product.sliced_weight_g,
        "print_duration_minutes": product.print_duration_minutes,
        "carton_model": product.carton_model,
        "suggested_shipping_weight_g": product.suggested_shipping_weight_g,
        "nas_directory_unc": product.nas_directory_unc,
        "nas_archived": bool(product.nas_directory_unc),
        "model_3mf_filename": product.model_3mf_filename,
        "gallery_json": product.gallery_json,
        "image_url": product_image_url(product.gallery_json),
        "source_channel": product.source_channel,
    }


def _stock_read(stock: InventoryStock) -> dict[str, object]:
    return {
        "id": stock.id,
        "warehouse_id": stock.warehouse_id,
        "warehouse_name": stock.warehouse.name,
        "product_id": stock.product_id,
        "sku": stock.product.sku,
        "product_name": stock.product.name_zh,
        "total_quantity": stock.total_quantity,
        "reserved_quantity": stock.reserved_quantity,
        "available_quantity": stock.available_quantity,
        "in_transit_quantity": stock.in_transit_quantity,
        "safety_stock_min": stock.safety_stock_min,
        "below_safety_stock": stock.available_quantity <= stock.safety_stock_min,
        "cost_price": stock.product.cost_price,
        "location_id": stock.location_id,
    }


def _transaction_read(row: InventoryTransaction) -> dict[str, object]:
    return {
        "id": row.id,
        "product_id": row.product_id,
        "sku": row.product.sku,
        "product_name": row.product.name_zh,
        "warehouse_id": row.warehouse_id,
        "warehouse_name": row.warehouse.name,
        "location_id": row.location_id,
        "transaction_type": row.transaction_type,
        "quantity_change": row.quantity_change,
        "quantity_before": row.quantity_before,
        "quantity_after": row.quantity_after,
        "unit_cost": row.unit_cost,
        "reference_no": row.reference_no,
        "remarks": row.remarks,
        "operator_name": row.operator_name,
        "created_at": row.created_at,
    }


def _order_read(order: PurchasingOrder) -> dict[str, object]:
    return {
        "id": order.id,
        "po_number": order.po_number,
        "supplier_name": order.supplier_name,
        "source_platform": order.source_platform,
        "warehouse_id": order.target_warehouse_id,
        "warehouse_name": order.target_warehouse.name if order.target_warehouse else None,
        "status": order.status,
        "total_amount": order.total_amount,
        "shipping_fee": order.shipping_fee,
        "procurement_total": order.total_amount + order.shipping_fee,
        "external_order_id": order.external_order_id,
        "order_1688_no": order.external_order_id,
        "tracking_number": order.tracking_number,
        "carrier_name": order.carrier_name,
        "operator": order.operator,
        "note": order.note,
        "created_at": order.created_at,
        "items": [
            {
                "id": item.id,
                "product_id": item.product_id,
                "sku": item.product.sku if item.product else None,
                "product_name": item.product.name_zh if item.product else None,
                "supplier_sku_title": item.supplier_sku_title,
                "supplier_product_url": item.supplier_product_url,
                "quantity_ordered": item.quantity_ordered,
                "quantity_received": item.quantity_received,
                "unit_price": item.unit_price,
                "line_total": item.unit_price * item.quantity_ordered,
            }
            for item in order.items
        ],
    }
