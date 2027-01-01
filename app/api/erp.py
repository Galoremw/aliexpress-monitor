"""Product listing draft APIs used by the ERP workbench."""

from __future__ import annotations

from datetime import datetime, timezone
from decimal import Decimal, ROUND_HALF_UP
from itertools import permutations
from pathlib import Path
import re
import unicodedata
from typing import Literal

from fastapi import APIRouter, Depends, File, HTTPException, Query, UploadFile, status
from fastapi.responses import FileResponse
from pydantic import BaseModel, ConfigDict, Field, model_validator
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core.auth import require_authenticated
from app.core.config import get_settings
from app.db.models import ListingDianxiaomiHandoff, ProductListingDraft
from app.db.session import get_db
from app.services.listing_images import (
    LISTING_IMAGE_FILENAME,
    listing_image_directory,
    save_listing_image,
)
from app.services.listing_push import (
    ListingPushError,
    dianxiaomi_bridge_payload,
    dianxiaomi_listing_payload,
    listing_payload_idempotency_key,
    push_to_dianxiaomi,
)


router = APIRouter(
    prefix="/api/erp/listing-drafts",
    tags=["ERP product listing drafts"],
    dependencies=[Depends(require_authenticated)],
)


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
            raise ValueError("清除 SKU 生成来源的索引不能重复")
        if any(
            index < 0 or index >= len(self.variants)
            for index in self.clear_generated_sku_indexes
        ):
            raise ValueError("清除 SKU 生成来源的索引超出变体范围")
        seen: dict[str, int] = {}
        for index, variant in enumerate(self.variants, start=1):
            sku_code = variant.sku_code.strip()
            if not sku_code:
                continue
            normalized = normalize_sku_code(sku_code)
            if not normalized:
                raise ValueError(f"第 {index} 个变体 SKU 规范化后为空")
            previous_index = seen.get(normalized)
            if previous_index is not None:
                raise ValueError(
                    f"同一草稿内 SKU 规范化后重复：变体 {previous_index} 和变体 {index}（{normalized}）"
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
        "sku_config": draft.sku_config_json or {},
        "title": draft.title,
        "title_review": _title_review(draft.title),
        "category_path": draft.category_path,
        "attributes": draft.attributes_json,
        "variants": serialized_variants,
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
        "platform_push_result": draft.platform_push_result_json,
        "dianxiaomi_push_result": draft.dianxiaomi_push_result_json,
        "created_at": draft.created_at,
        "updated_at": draft.updated_at,
    }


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


def _apply_payload(draft: ProductListingDraft, payload: ListingDraftWrite) -> None:
    values = payload.model_dump(mode="json")
    previous_variants = draft.variants_json or []
    clear_generated_sku_indexes = set(values["clear_generated_sku_indexes"])
    draft.platform = values["platform"]
    draft.store_name = values["store_name"]
    draft.sku_config_json = {
        "shop_prefix": values["sku_config"].get("shop_prefix", "")[:64],
        "model_code": values["sku_config"].get("model_code", "")[:64],
    }
    draft.title = values["title"]
    draft.category_path = values["category_path"]
    draft.attributes_json = {key.strip(): value.strip() for key, value in values["attributes"].items() if key.strip()}
    next_variants = []
    for index, variant in enumerate(values["variants"]):
        sku_code = str(variant.get("sku_code") or "").strip()
        previous = previous_variants[index] if index < len(previous_variants) else {}
        previous_code = str(previous.get("sku_code") or "").strip()
        previous_generated_value = previous.get(_SKU_GENERATION_VALUE_KEY)
        previous_generated_source = previous.get(_SKU_GENERATION_SOURCE_KEY)
        was_persisted_generated = bool(
            sku_code
            and index not in clear_generated_sku_indexes
            and previous_code == sku_code
            and previous_generated_value == previous_code
            and previous_generated_source == _SKU_GENERATION_SOURCE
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


@router.post("/{draft_id}/images", status_code=status.HTTP_201_CREATED)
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


@router.get("/{draft_id}/images/{filename}", include_in_schema=False)
def get_listing_image(
    draft_id: int, filename: str, db: Session = Depends(get_db)
) -> FileResponse:
    if db.get(ProductListingDraft, draft_id) is None or not LISTING_IMAGE_FILENAME.fullmatch(filename):
        raise HTTPException(status_code=404, detail="Listing image not found")
    path = None
    try:
        configured_directory = listing_image_directory(draft_id, allow_public_static_read=True)
    except (RuntimeError, ValueError) as error:
        raise HTTPException(status_code=500, detail="Listing image storage path is invalid") from error
    configured_path = (configured_directory / filename).resolve()
    if configured_path.parent == configured_directory and configured_path.is_file():
        path = configured_path
    else:
        path = _legacy_listing_image_path(draft_id, filename)
    if path is None:
        raise HTTPException(status_code=404, detail="Listing image not found")
    return FileResponse(
        path,
        headers={"X-Content-Type-Options": "nosniff", "Cache-Control": "private, no-store"},
    )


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


@router.post("/{draft_id}/generate-skus")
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
        generated_value = variant.get(_SKU_GENERATION_VALUE_KEY)
        generated_source = variant.get(_SKU_GENERATION_SOURCE_KEY)
        has_generated_provenance = bool(
            sku_code
            and generated_value == sku_code
            and generated_source == _SKU_GENERATION_SOURCE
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
                errors.append(f"变体 {index} 缺少店铺前缀、款式编码或规格片段")
                continue
            if len(generated_sku) > 128:
                errors.append(f"变体 {index} 的建议 SKU 超过 128 个字符")
                continue
            variant["sku_code"] = generated_sku
            variant[_SKU_GENERATION_VALUE_KEY] = generated_sku
            variant[_SKU_GENERATION_SOURCE_KEY] = _SKU_GENERATION_SOURCE
            generated_count += 1
        elif not has_generated_provenance:
            variant.pop(_SKU_GENERATION_VALUE_KEY, None)
            variant.pop(_SKU_GENERATION_SOURCE_KEY, None)

    seen: dict[str, int] = {}
    for index, variant in enumerate(next_variants, start=1):
        sku_code = str(variant.get("sku_code") or "").strip()
        if not sku_code:
            continue
        normalized = normalize_sku_code(sku_code)
        if not normalized:
            errors.append(f"变体 {index} 的 SKU 规范化后为空")
            continue
        previous_index = seen.get(normalized)
        if previous_index is not None:
            errors.append(
                f"同一草稿内 SKU 规范化后重复：变体 {previous_index} 和变体 {index}（{normalized}）"
            )
        else:
            seen[normalized] = index
    if errors:
        raise HTTPException(status_code=422, detail="；".join(errors))

    draft.variants_json = next_variants
    draft.updated_at = datetime.now(timezone.utc)
    db.commit()
    db.refresh(draft)
    result = serialize_draft(draft)
    result["sku_generation"] = {"updated": generated_count}
    return result


@router.post("/{draft_id}/push/platform-draft")
def push_to_platform_draft_box(draft_id: int, db: Session = Depends(get_db)) -> dict:
    if db.get(ProductListingDraft, draft_id) is None:
        raise HTTPException(status_code=404, detail="Listing draft not found")
    raise HTTPException(
        status_code=status.HTTP_501_NOT_IMPLEMENTED,
        detail="Platform draft submission is reserved; no listing API is called.",
    )


@router.post("/{draft_id}/push/dianxiaomi-collection")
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
                draft,
                base_url=settings.base_url,
                idempotency_key=idempotency_key,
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
