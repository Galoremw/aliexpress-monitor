"""AliExpress SKU to 1688 supplier mapping and demand workbench APIs."""

from __future__ import annotations

from datetime import datetime, timezone
from decimal import Decimal
from typing import Any
from uuid import uuid4

from fastapi import APIRouter, Depends, HTTPException, Query, Request, status
from fastapi.responses import Response
from pydantic import BaseModel, ConfigDict, Field, model_validator
from sqlalchemy import select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core.auth import require_authenticated
from app.db.models import (
    CommodityProduct,
    ProcurementOrderAudit,
    ProcurementSkuMapping,
    PurchasingOrder,
    PurchasingOrderItem,
    Warehouse,
)
from app.db.session import get_db
from app.services.procurement_sku_mappings import (
    mapping_candidates_from_purchases,
    mapping_demand_rows,
    normalize_import_rows,
    offer_id_from_url,
    parse_mapping_file,
    validate_offer_url,
)

router = APIRouter(
    prefix="/api/procurement",
    tags=["Procurement SKU mappings"],
    dependencies=[Depends(require_authenticated)],
)


class MappingWriteInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    product_id: int = Field(gt=0)
    store_name: str = Field(min_length=1, max_length=255)
    listing_product_id: str = Field(default="", max_length=128)
    platform_sku: str = Field(min_length=1, max_length=128)
    variant_key: str = Field(default="", max_length=255)
    source_offer_id: str | None = Field(default=None, max_length=128)
    source_offer_url: str | None = Field(default=None, max_length=2048)
    source_item_title: str = Field(default="", max_length=512)
    spec_values: dict[str, Any] = Field(default_factory=dict)
    unit_price: Decimal = Field(ge=0, max_digits=10, decimal_places=4)
    currency: str = Field(default="CNY", min_length=3, max_length=8)
    moq: int = Field(default=1, gt=0, le=1_000_000)
    supplier_name: str = Field(min_length=1, max_length=255)
    wangwang: str | None = Field(default=None, max_length=128)
    notes: str | None = None
    is_active: bool = True
    is_default: bool = False

    @model_validator(mode="after")
    def validate_offer_and_default(self) -> MappingWriteInput:
        self.store_name = self.store_name.strip()
        self.platform_sku = self.platform_sku.strip()
        self.listing_product_id = self.listing_product_id.strip()
        self.variant_key = self.variant_key.strip()
        self.supplier_name = self.supplier_name.strip()
        self.currency = self.currency.strip().upper()
        self.source_offer_id = (self.source_offer_id or "").strip() or None
        if not self.store_name or not self.platform_sku:
            raise ValueError("store name and AliExpress SKU must not be blank")
        if not self.supplier_name:
            raise ValueError("supplier name must not be blank")
        if not 3 <= len(self.currency) <= 8:
            raise ValueError("currency must contain 3 to 8 characters")
        self.source_offer_url = validate_offer_url(self.source_offer_url, self.source_offer_id)
        if not self.source_offer_id:
            self.source_offer_id = offer_id_from_url(self.source_offer_url)
        if self.is_default and not self.is_active:
            raise ValueError("an inactive mapping cannot be the default source")
        return self


class MappingPatchInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    product_id: int | None = Field(default=None, gt=0)
    store_name: str | None = Field(default=None, min_length=1, max_length=255)
    listing_product_id: str | None = Field(default=None, max_length=128)
    platform_sku: str | None = Field(default=None, min_length=1, max_length=128)
    variant_key: str | None = Field(default=None, max_length=255)
    source_offer_id: str | None = Field(default=None, max_length=128)
    source_offer_url: str | None = Field(default=None, max_length=2048)
    source_item_title: str | None = Field(default=None, max_length=512)
    spec_values: dict[str, Any] | None = None
    unit_price: Decimal | None = Field(default=None, ge=0, max_digits=10, decimal_places=4)
    currency: str | None = Field(default=None, min_length=3, max_length=8)
    moq: int | None = Field(default=None, gt=0, le=1_000_000)
    supplier_name: str | None = Field(default=None, min_length=1, max_length=255)
    wangwang: str | None = Field(default=None, max_length=128)
    notes: str | None = None
    is_active: bool | None = None
    is_default: bool | None = None


class MappingRowsInput(BaseModel):
    rows: list[dict[str, Any]] = Field(min_length=1, max_length=1000)


class WorkbenchOrderInput(BaseModel):
    mapping_id: int = Field(gt=0)
    warehouse_id: int = Field(gt=0)
    quantity: int = Field(gt=0, le=1_000_000)
    unit_price: Decimal | None = Field(default=None, ge=0, max_digits=10, decimal_places=4)
    operator: str | None = Field(default=None, max_length=64)
    note: str | None = None


def _mapping_read(mapping: ProcurementSkuMapping) -> dict[str, Any]:
    product = mapping.product
    return {
        "id": mapping.id,
        "product_id": mapping.product_id,
        "erp_sku": product.sku if product else None,
        "product_name": product.name_zh if product else None,
        "store_name": mapping.store_name,
        "listing_product_id": mapping.listing_product_id,
        "platform_sku": mapping.platform_sku,
        "variant_key": mapping.variant_key,
        "source_offer_id": mapping.source_offer_id,
        "source_offer_url": mapping.source_offer_url,
        "source_item_title": mapping.source_item_title,
        "spec_values": mapping.spec_values,
        "unit_price": mapping.unit_price,
        "currency": mapping.currency,
        "moq": mapping.moq,
        "supplier_name": mapping.supplier_name,
        "wangwang": mapping.wangwang,
        "notes": mapping.notes,
        "is_active": mapping.is_active,
        "is_default": mapping.is_default,
        "created_at": mapping.created_at,
        "updated_at": mapping.updated_at,
    }


def _mapping_or_404(db: Session, mapping_id: int) -> ProcurementSkuMapping:
    mapping = db.get(ProcurementSkuMapping, mapping_id)
    if mapping is None:
        raise HTTPException(status_code=404, detail="SKU 映射不存在")
    return mapping


def _validated_row(db: Session, row: dict[str, Any]) -> tuple[dict[str, Any] | None, list[str]]:
    try:
        normalized = normalize_import_rows([row])[0]
        payload = MappingWriteInput.model_validate(normalized)
    except Exception as exc:
        if hasattr(exc, "errors"):
            errors = [" / ".join(str(part) for part in error["loc"]) + ": " + error["msg"] for error in exc.errors()]
        else:
            errors = [str(exc)]
        return None, errors
    if db.get(CommodityProduct, payload.product_id) is None:
        return None, [f"ERP 商品 ID {payload.product_id} 不存在"]
    return payload.model_dump(), []


def _preview_rows(db: Session, rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    preview: list[dict[str, Any]] = []
    seen_sources: set[tuple[str, str, str, str, str]] = set()
    default_counts: dict[tuple[str, str], int] = {}
    for index, raw in enumerate(rows, start=1):
        values, errors = _validated_row(db, raw)
        record: dict[str, Any] = {"row": index, "values": values or raw, "errors": errors}
        if values:
            source_key = (
                values["store_name"],
                values["listing_product_id"],
                values["platform_sku"],
                values["variant_key"],
                values["source_offer_url"],
            )
            if source_key in seen_sources:
                record["errors"].append("重复的店铺 SKU 与 1688 offer 行")
            seen_sources.add(source_key)
            if values["is_default"]:
                default_key = (values["store_name"], values["platform_sku"])
                default_counts[default_key] = default_counts.get(default_key, 0) + 1
            existing = db.scalar(
                select(ProcurementSkuMapping).where(
                    ProcurementSkuMapping.store_name == values["store_name"],
                    ProcurementSkuMapping.listing_product_id == values["listing_product_id"],
                    ProcurementSkuMapping.platform_sku == values["platform_sku"],
                    ProcurementSkuMapping.variant_key == values["variant_key"],
                    ProcurementSkuMapping.source_offer_url == values["source_offer_url"],
                )
            )
            record["action"] = "update" if existing else "create"
            record["mapping_id"] = existing.id if existing else None
        else:
            record["action"] = "invalid"
            record["mapping_id"] = None
        preview.append(record)
    for record in preview:
        values = record["values"]
        if record["action"] != "invalid" and values.get("is_default"):
            key = (values["store_name"], values["platform_sku"])
            if default_counts[key] > 1:
                record["errors"].append("同一店铺 SKU 在本次文件中不能指定多个默认货源")
    return preview


def _clear_default_key(
    db: Session, store_name: str, platform_sku: str, *, mapping_id: int | None = None
) -> None:
    db.execute(
        update(ProcurementSkuMapping)
        .where(
            ProcurementSkuMapping.store_name == store_name,
            ProcurementSkuMapping.platform_sku == platform_sku,
            ProcurementSkuMapping.id != mapping_id if mapping_id is not None else True,
            ProcurementSkuMapping.is_default.is_(True),
        )
        .values(is_default=False)
    )
    db.flush()


def _apply_mapping(db: Session, values: dict[str, Any], existing: ProcurementSkuMapping | None) -> ProcurementSkuMapping:
    if values["is_default"]:
        _clear_default_key(
            db,
            values["store_name"],
            values["platform_sku"],
            mapping_id=existing.id if existing else None,
        )
    mapping = existing or ProcurementSkuMapping(**values)
    if existing:
        for key, value in values.items():
            setattr(mapping, key, value)
    db.add(mapping)
    db.flush()
    return mapping


@router.get("/mappings")
def list_procurement_mappings(
    store_name: str | None = Query(default=None, max_length=255),
    sku: str | None = Query(default=None, max_length=128),
    active: bool | None = None,
    db: Session = Depends(get_db),
) -> list[dict[str, Any]]:
    statement = select(ProcurementSkuMapping).order_by(
        ProcurementSkuMapping.store_name,
        ProcurementSkuMapping.platform_sku,
        ProcurementSkuMapping.is_default.desc(),
        ProcurementSkuMapping.id,
    )
    if store_name:
        statement = statement.where(ProcurementSkuMapping.store_name == store_name.strip())
    if sku:
        statement = statement.where(ProcurementSkuMapping.platform_sku.ilike(f"%{sku.strip()}%"))
    if active is not None:
        statement = statement.where(ProcurementSkuMapping.is_active.is_(active))
    return [_mapping_read(mapping) for mapping in db.scalars(statement)]


@router.get("/mappings/{mapping_id}")
def get_procurement_mapping(mapping_id: int, db: Session = Depends(get_db)) -> dict[str, Any]:
    return _mapping_read(_mapping_or_404(db, mapping_id))


@router.post("/mappings", status_code=status.HTTP_201_CREATED)
def create_procurement_mapping(
    payload: MappingWriteInput, db: Session = Depends(get_db)
) -> dict[str, Any]:
    if db.get(CommodityProduct, payload.product_id) is None:
        raise HTTPException(status_code=404, detail="ERP 商品不存在")
    values = payload.model_dump()
    if values["is_default"]:
        _clear_default_key(db, values["store_name"], values["platform_sku"])
    mapping = ProcurementSkuMapping(**values)
    db.add(mapping)
    try:
        db.commit()
    except IntegrityError as exc:
        db.rollback()
        raise HTTPException(status_code=409, detail="该店铺 SKU 已有相同 offer 或冲突的默认货源") from exc
    db.refresh(mapping)
    return _mapping_read(mapping)


@router.patch("/mappings/{mapping_id}")
def update_procurement_mapping(
    mapping_id: int, payload: MappingPatchInput, db: Session = Depends(get_db)
) -> dict[str, Any]:
    mapping = _mapping_or_404(db, mapping_id)
    merged = {
        key: getattr(mapping, key)
        for key in MappingWriteInput.model_fields
    }
    merged.update(payload.model_dump(exclude_unset=True))
    try:
        values = MappingWriteInput.model_validate(merged).model_dump()
    except Exception as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    if db.get(CommodityProduct, values["product_id"]) is None:
        raise HTTPException(status_code=404, detail="ERP 商品不存在")
    try:
        if values["is_default"]:
            _clear_default_key(
                db,
                values["store_name"],
                values["platform_sku"],
                mapping_id=mapping.id,
            )
        for key, value in values.items():
            setattr(mapping, key, value)
        db.flush()
        db.commit()
    except IntegrityError as exc:
        db.rollback()
        raise HTTPException(status_code=409, detail="该店铺 SKU 已有相同 offer 或冲突的默认货源") from exc
    db.refresh(mapping)
    return _mapping_read(mapping)


@router.delete("/mappings/{mapping_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_procurement_mapping(mapping_id: int, db: Session = Depends(get_db)) -> Response:
    mapping = _mapping_or_404(db, mapping_id)
    db.delete(mapping)
    db.commit()
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.get("/mappings/import/template.csv")
def procurement_mapping_import_template() -> Response:
    headers = (
        "product_id,store_name,listing_product_id,platform_sku,variant_key,source_offer_id,"
        "source_offer_url,source_item_title,spec_values,unit_price,currency,moq,supplier_name,"
        "wangwang,notes,is_active,is_default\n"
    )
    return Response(
        content=headers,
        media_type="text/csv; charset=utf-8",
        headers={"Content-Disposition": "attachment; filename=procurement-sku-mappings-template.csv"},
    )


@router.post("/mappings/import/preview-file")
async def preview_procurement_mapping_file(
    request: Request,
    filename: str = Query(min_length=1, max_length=255),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    try:
        raw_rows = parse_mapping_file(filename, await request.body())
        rows = normalize_import_rows(raw_rows)
    except Exception as exc:
        raise HTTPException(status_code=422, detail=f"文件无法读取：{exc}") from exc
    return {"filename": filename, "rows": _preview_rows(db, rows)}


@router.post("/mappings/import/preview")
def preview_procurement_mappings(
    payload: MappingRowsInput, db: Session = Depends(get_db)
) -> dict[str, Any]:
    try:
        rows = normalize_import_rows(payload.rows)
    except Exception as exc:
        raise HTTPException(status_code=422, detail=f"导入数据格式错误：{exc}") from exc
    return {"rows": _preview_rows(db, rows)}


@router.post("/mappings/import/commit")
def commit_procurement_mappings(
    payload: MappingRowsInput, db: Session = Depends(get_db)
) -> dict[str, Any]:
    try:
        rows = normalize_import_rows(payload.rows)
    except Exception as exc:
        raise HTTPException(status_code=422, detail=f"导入数据格式错误：{exc}") from exc
    preview = _preview_rows(db, rows)
    results = []
    created = 0
    updated = 0
    for row, checked in zip(rows, preview, strict=True):
        if checked["errors"]:
            results.append({**checked, "result": "skipped"})
            continue
        values = checked["values"]
        existing = db.scalar(
            select(ProcurementSkuMapping).where(
                ProcurementSkuMapping.store_name == values["store_name"],
                ProcurementSkuMapping.listing_product_id == values["listing_product_id"],
                ProcurementSkuMapping.platform_sku == values["platform_sku"],
                ProcurementSkuMapping.variant_key == values["variant_key"],
                ProcurementSkuMapping.source_offer_url == values["source_offer_url"],
            )
        )
        try:
            with db.begin_nested():
                mapping = _apply_mapping(db, values, existing)
            if existing:
                updated += 1
            else:
                created += 1
            results.append({**checked, "mapping_id": mapping.id, "result": "updated" if existing else "created"})
        except IntegrityError:
            results.append({**checked, "errors": ["数据库中存在重复货源或默认货源冲突"], "result": "skipped"})
    db.commit()
    return {"created": created, "updated": updated, "skipped": sum(row["result"] == "skipped" for row in results), "rows": results}


@router.post("/mappings/derive-from-purchases")
def derive_procurement_mappings(db: Session = Depends(get_db)) -> dict[str, Any]:
    candidates = mapping_candidates_from_purchases(db)
    created = []
    skipped = []
    for candidate in candidates:
        existing = db.scalar(
            select(ProcurementSkuMapping).where(
                ProcurementSkuMapping.store_name == candidate["store_name"],
                ProcurementSkuMapping.platform_sku == candidate["platform_sku"],
                ProcurementSkuMapping.source_offer_url == candidate["source_offer_url"],
            )
        )
        if existing:
            skipped.append({"store_name": candidate["store_name"], "platform_sku": candidate["platform_sku"], "reason": "already mapped"})
            continue
        mapping = ProcurementSkuMapping(**candidate)
        db.add(mapping)
        created.append(mapping)
    db.commit()
    return {
        "created_count": len(created),
        "skipped_count": len(skipped),
        "created": [_mapping_read(mapping) for mapping in created],
        "skipped": skipped,
        "note": "Derived rows are candidates only and are never selected as default automatically.",
    }


@router.get("/workbench")
def procurement_demand_workbench(
    warehouse_id: int | None = Query(default=None, ge=1),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    if warehouse_id is not None and db.get(Warehouse, warehouse_id) is None:
        raise HTTPException(status_code=404, detail="目标仓库不存在")
    rows = mapping_demand_rows(db, warehouse_id=warehouse_id)
    return {"items": rows, "total": len(rows), "warehouse_id": warehouse_id}


@router.post("/workbench/orders", status_code=status.HTTP_201_CREATED)
def create_demand_procurement_draft(
    payload: WorkbenchOrderInput, db: Session = Depends(get_db)
) -> dict[str, Any]:
    mapping = _mapping_or_404(db, payload.mapping_id)
    if not mapping.is_active or not mapping.is_default:
        raise HTTPException(status_code=409, detail="只有启用的默认货源可以从需求工作台建立草稿")
    warehouse = db.get(Warehouse, payload.warehouse_id)
    if warehouse is None:
        raise HTTPException(status_code=404, detail="目标仓库不存在")
    if payload.quantity < mapping.moq:
        raise HTTPException(status_code=422, detail=f"采购数量不能低于起订量 {mapping.moq}")
    unit_price = payload.unit_price if payload.unit_price is not None else mapping.unit_price
    order = PurchasingOrder(
        po_number=f"PO-{datetime.now(timezone.utc):%Y%m%d}-{uuid4().hex[:8].upper()}",
        supplier_name=mapping.supplier_name,
        source_platform="1688",
        target_warehouse_id=warehouse.id,
        status="draft",
        total_amount=unit_price * payload.quantity,
        operator=payload.operator,
        note=payload.note,
        items=[
            PurchasingOrderItem(
                product_id=mapping.product_id,
                supplier_sku_title=mapping.source_item_title or mapping.variant_key or None,
                supplier_product_url=mapping.source_offer_url,
                procurement_mapping_id=mapping.id,
                source_store_name=mapping.store_name,
                source_listing_product_id=mapping.listing_product_id,
                source_platform_sku=mapping.platform_sku,
                source_variant_key=mapping.variant_key,
                quantity_ordered=payload.quantity,
                unit_price=unit_price,
            )
        ],
    )
    db.add(order)
    db.flush()
    db.add(
        ProcurementOrderAudit(
            po_id=order.id,
            event_key="created",
            event_type="draft_created",
            from_status=None,
            to_status="draft",
            payload_json={"mapping_id": mapping.id, "quantity": payload.quantity},
        )
    )
    db.commit()
    db.refresh(order)
    return {
        "id": order.id,
        "po_number": order.po_number,
        "status": order.status,
        "supplier_name": order.supplier_name,
        "supplier_offer_url": mapping.source_offer_url,
        "quantity": order.items[0].quantity_ordered,
        "unit_price": order.items[0].unit_price,
        "estimated_total": order.total_amount,
    }
