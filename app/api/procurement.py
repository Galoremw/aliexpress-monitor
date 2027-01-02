"""Procurement workbench APIs backed by purchasing and inventory records."""

from __future__ import annotations

from datetime import datetime, timezone
from decimal import Decimal
from uuid import uuid4

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field
from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session, joinedload, selectinload

from app.core.auth import require_authenticated
from app.db.models import (
    CommodityProduct,
    InventoryStock,
    ProcurementOrderAudit,
    PurchasingOrder,
    PurchasingOrderItem,
    Warehouse,
    WarehouseLocation,
)
from app.db.session import get_db
from app.services.inventory import receive_stock

router = APIRouter(
    prefix="/api/procurement",
    tags=["Procurement workbench"],
    dependencies=[Depends(require_authenticated)],
)

TAB_STATUSES = {
    "draft": ("draft",),
    "review": ("ordered_unpaid",),
    "transit": ("pending_arrival",),
    "completed": ("completed",),
    "cancelled": ("cancelled",),
    "pending_receipt": ("partially_received",),
    "received": ("partially_received", "completed", "reconciled"),
    "reconciled": ("reconciled",),
}


class DraftItemInput(BaseModel):
    product_id: int = Field(gt=0)
    supplier_sku_title: str | None = Field(default=None, max_length=255)
    supplier_product_url: str | None = Field(default=None, max_length=2048)
    quantity_ordered: int = Field(gt=0, le=1_000_000)
    unit_price: Decimal = Field(ge=0, max_digits=10, decimal_places=4)


class DraftOrderInput(BaseModel):
    supplier_name: str = Field(min_length=1, max_length=128)
    target_warehouse_id: int = Field(gt=0)
    operator: str | None = Field(default=None, max_length=64)
    shipping_fee: Decimal = Field(default=Decimal("0"), ge=0, max_digits=8, decimal_places=2)
    external_order_id: str | None = Field(default=None, max_length=64)
    tracking_number: str | None = Field(default=None, max_length=64)
    carrier_name: str | None = Field(default=None, max_length=64)
    note: str | None = None
    items: list[DraftItemInput] = Field(min_length=1, max_length=100)


class ArrivedItemInput(BaseModel):
    item_id: int = Field(gt=0)
    quantity: int = Field(gt=0, le=1_000_000)


class ArrivalInput(BaseModel):
    items: list[ArrivedItemInput] = Field(min_length=1, max_length=100)
    idempotency_key: str = Field(default_factory=lambda: uuid4().hex, min_length=8, max_length=128)


class ReceiptItemInput(BaseModel):
    item_id: int = Field(gt=0)
    quantity: int = Field(gt=0, le=1_000_000)
    zone_name: str | None = Field(default=None, min_length=1, max_length=128)
    shelf_code: str | None = Field(default=None, min_length=1, max_length=64)


class ReceiptInput(BaseModel):
    items: list[ReceiptItemInput] | None = Field(default=None, max_length=100)
    zone_name: str = Field(default="默认区", min_length=1, max_length=128)
    shelf_code: str | None = Field(default=None, min_length=1, max_length=64)
    operator_name: str | None = Field(default=None, max_length=128)
    remarks: str | None = Field(default=None, max_length=1000)
    idempotency_key: str = Field(default_factory=lambda: uuid4().hex, min_length=8, max_length=128)


class RecordOrderedItemInput(BaseModel):
    item_id: int = Field(gt=0)
    quantity: int = Field(gt=0, le=1_000_000)
    unit_price: Decimal = Field(ge=0, max_digits=10, decimal_places=4)


class RecordOrderedInput(BaseModel):
    external_order_id: str = Field(min_length=1, max_length=64)
    ordered_at: datetime
    operator_name: str | None = Field(default=None, max_length=128)
    note: str | None = Field(default=None, max_length=2000)
    items: list[RecordOrderedItemInput] = Field(min_length=1, max_length=100)


def _default_warehouse(db: Session) -> Warehouse | None:
    return (
        db.scalar(select(Warehouse).where(Warehouse.code == "WH_TX"))
        or db.get(Warehouse, 3)
        or db.scalar(select(Warehouse).where(Warehouse.is_default.is_(True)).order_by(Warehouse.id))
    )


def _order_query():
    return select(PurchasingOrder).options(
        joinedload(PurchasingOrder.target_warehouse),
        selectinload(PurchasingOrder.items).joinedload(PurchasingOrderItem.product),
        selectinload(PurchasingOrder.audit_events),
    )


def _order_read(order: PurchasingOrder) -> dict[str, object]:
    items = []
    for item in order.items:
        product = item.product
        gallery = product.gallery_json if product and isinstance(product.gallery_json, list) else []
        image_url = next(
            (
                image
                for image in gallery
                if isinstance(image, str) and image.startswith(("https://", "http://"))
            ),
            None,
        )
        items.append(
            {
                "id": item.id,
                "product_id": item.product_id,
                "sku": product.sku if product else "",
                "product_name": product.name_zh if product else "商品已删除",
                "product_name_en": product.name_en if product else None,
                "image_url": image_url,
                "supplier_sku_title": item.supplier_sku_title,
                "supplier_product_url": item.supplier_product_url,
                "procurement_mapping_id": item.procurement_mapping_id,
                "source_store_name": item.source_store_name,
                "source_listing_product_id": item.source_listing_product_id,
                "source_platform_sku": item.source_platform_sku,
                "source_variant_key": item.source_variant_key,
                "quantity_ordered": item.quantity_ordered,
                "quantity_received": item.quantity_received,
                "quantity_remaining": item.quantity_ordered - item.quantity_received,
                "unit_price": item.unit_price,
                "line_total": item.unit_price * item.quantity_ordered,
            }
        )
    return {
        "id": order.id,
        "po_number": order.po_number,
        "supplier_name": order.supplier_name,
        "source_platform": order.source_platform,
        "warehouse_id": order.target_warehouse_id,
        "warehouse_code": order.target_warehouse.code if order.target_warehouse else None,
        "warehouse_name": order.target_warehouse.name if order.target_warehouse else None,
        "status": order.status,
        "total_amount": order.total_amount,
        "shipping_fee": order.shipping_fee,
        "procurement_total": order.total_amount + order.shipping_fee,
        "external_order_id": order.external_order_id,
        "ordered_at": order.ordered_at,
        "reconciled_at": order.reconciled_at,
        "tracking_number": order.tracking_number,
        "carrier_name": order.carrier_name,
        "operator": order.operator,
        "note": order.note,
        "created_at": order.created_at,
        "updated_at": order.updated_at,
        "items": items,
        "total_quantity": sum(item["quantity_ordered"] for item in items),
        "received_quantity": sum(item["quantity_received"] for item in items),
        "audit_events": [
            {
                "event_type": event.event_type,
                "from_status": event.from_status,
                "to_status": event.to_status,
                "payload": event.payload_json,
                "created_at": event.created_at,
            }
            for event in order.audit_events
        ],
    }


def _audit_transition(
    db: Session,
    order: PurchasingOrder,
    *,
    event_key: str,
    event_type: str,
    from_status: str | None,
    to_status: str,
    payload: dict[str, object] | None = None,
) -> None:
    db.add(
        ProcurementOrderAudit(
            po_id=order.id,
            event_key=event_key,
            event_type=event_type,
            from_status=from_status,
            to_status=to_status,
            payload_json=payload or {},
        )
    )


def _get_order(db: Session, order_id: int, *, lock: bool = False) -> PurchasingOrder:
    statement = _order_query().where(PurchasingOrder.id == order_id)
    if lock:
        statement = statement.with_for_update().execution_options(populate_existing=True)
    order = db.scalar(statement)
    if order is None:
        raise HTTPException(status_code=404, detail="采购单不存在")
    return order


def _quantity_in_transit(db: Session, warehouse_id: int, product_id: int) -> InventoryStock | None:
    return db.scalar(
        select(InventoryStock)
        .where(
            InventoryStock.warehouse_id == warehouse_id,
            InventoryStock.product_id == product_id,
        )
        .with_for_update()
    )


@router.get("/meta")
def procurement_meta(db: Session = Depends(get_db)) -> dict[str, object]:
    warehouses = list(db.scalars(select(Warehouse).order_by(Warehouse.name, Warehouse.id)))
    operators = list(
        db.scalars(
            select(PurchasingOrder.operator)
            .where(PurchasingOrder.operator.is_not(None), PurchasingOrder.operator != "")
            .distinct()
            .order_by(PurchasingOrder.operator)
        )
    )
    default = _default_warehouse(db)
    return {
        "warehouses": [{"id": row.id, "code": row.code, "name": row.name} for row in warehouses],
        "operators": operators,
        "default_warehouse_id": default.id if default else None,
    }


@router.get("/catalog")
def procurement_catalog(
    keyword: str | None = Query(default=None, max_length=128),
    limit: int = Query(default=200, ge=1, le=500),
    db: Session = Depends(get_db),
) -> list[dict[str, object]]:
    statement = select(CommodityProduct)
    if keyword and keyword.strip():
        pattern = f"%{keyword.strip()}%"
        statement = statement.where(
            or_(
                CommodityProduct.sku.ilike(pattern),
                CommodityProduct.name_zh.ilike(pattern),
                CommodityProduct.name_en.ilike(pattern),
            )
        )
    products = db.scalars(statement.order_by(CommodityProduct.sku).limit(limit))
    return [
        {
            "id": product.id,
            "sku": product.sku,
            "name_zh": product.name_zh,
            "name_en": product.name_en,
            "cost_price": product.cost_price,
        }
        for product in products
    ]


@router.get("/summary")
def procurement_summary(
    warehouse_id: int | None = Query(default=None, ge=1), db: Session = Depends(get_db)
) -> dict[str, object]:
    base = select(PurchasingOrder)
    if warehouse_id is not None:
        base = base.where(PurchasingOrder.target_warehouse_id == warehouse_id)
    transit_total = db.scalar(
        select(func.coalesce(func.sum(PurchasingOrder.total_amount + PurchasingOrder.shipping_fee), 0))
        .where(PurchasingOrder.status == "pending_arrival")
        .where(PurchasingOrder.target_warehouse_id == warehouse_id if warehouse_id else True)
    ) or Decimal("0")
    month_start = datetime.now(timezone.utc).replace(day=1, hour=0, minute=0, second=0, microsecond=0)
    month_total = db.scalar(
        select(func.coalesce(func.sum(PurchasingOrder.total_amount + PurchasingOrder.shipping_fee), 0))
        .where(PurchasingOrder.created_at >= month_start)
        .where(PurchasingOrder.status != "cancelled")
        .where(PurchasingOrder.target_warehouse_id == warehouse_id if warehouse_id else True)
    ) or Decimal("0")
    waiting_items = db.scalar(
        select(func.coalesce(func.sum(PurchasingOrderItem.quantity_ordered - PurchasingOrderItem.quantity_received), 0))
        .join(PurchasingOrder, PurchasingOrder.id == PurchasingOrderItem.po_id)
        .where(PurchasingOrder.status == "pending_arrival")
        .where(PurchasingOrder.target_warehouse_id == warehouse_id if warehouse_id else True)
    ) or 0
    pending_receipt_count = db.scalar(
        select(func.count(PurchasingOrder.id))
        .where(PurchasingOrder.status == "partially_received")
        .where(PurchasingOrder.target_warehouse_id == warehouse_id if warehouse_id else True)
    ) or 0
    return {
        "in_transit_total": transit_total,
        "month_total": month_total,
        "waiting_item_quantity": int(waiting_items),
        "pending_receipt_count": int(pending_receipt_count),
    }


@router.get("/orders")
def procurement_orders(
    tab: str = Query(default="all", pattern="^(all|draft|review|transit|completed|cancelled|pending_receipt|received|reconciled)$"),
    keyword: str | None = Query(default=None, max_length=256),
    warehouse_id: int | None = Query(default=None, ge=1),
    operator: str | None = Query(default=None, max_length=64),
    time_field: str = Query(default="created", pattern="^(created|arrival)$"),
    date_from: datetime | None = None,
    date_to: datetime | None = None,
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=50, ge=1, le=200),
    db: Session = Depends(get_db),
) -> dict[str, object]:
    if date_from and date_to and date_from > date_to:
        raise HTTPException(status_code=422, detail="开始时间不能晚于结束时间")
    statement = _order_query()
    count_statement = select(func.count(PurchasingOrder.id))
    statuses = TAB_STATUSES.get(tab)
    if statuses:
        statement = statement.where(PurchasingOrder.status.in_(statuses))
        count_statement = count_statement.where(PurchasingOrder.status.in_(statuses))
    if warehouse_id is not None:
        statement = statement.where(PurchasingOrder.target_warehouse_id == warehouse_id)
        count_statement = count_statement.where(PurchasingOrder.target_warehouse_id == warehouse_id)
    if operator:
        statement = statement.where(PurchasingOrder.operator == operator)
        count_statement = count_statement.where(PurchasingOrder.operator == operator)
    if keyword and keyword.strip():
        pattern = f"%{keyword.strip()}%"
        item_match = select(PurchasingOrderItem.po_id).join(
            CommodityProduct, CommodityProduct.id == PurchasingOrderItem.product_id
        ).where(
            or_(
                CommodityProduct.sku.ilike(pattern),
                CommodityProduct.name_zh.ilike(pattern),
                CommodityProduct.name_en.ilike(pattern),
            )
        )
        match = or_(
            PurchasingOrder.po_number.ilike(pattern),
            PurchasingOrder.supplier_name.ilike(pattern),
            PurchasingOrder.tracking_number.ilike(pattern),
            PurchasingOrder.id.in_(item_match),
        )
        statement = statement.where(match)
        count_statement = count_statement.where(match)
    date_column = PurchasingOrder.created_at if time_field == "created" else PurchasingOrder.updated_at
    if date_from:
        statement = statement.where(date_column >= date_from)
        count_statement = count_statement.where(date_column >= date_from)
    if date_to:
        statement = statement.where(date_column <= date_to)
        count_statement = count_statement.where(date_column <= date_to)
    total = int(db.scalar(count_statement) or 0)
    rows = db.scalars(
        statement.order_by(PurchasingOrder.created_at.desc(), PurchasingOrder.id.desc())
        .offset((page - 1) * page_size)
        .limit(page_size)
    ).unique()
    status_counts = {
        status: int(count)
        for status, count in db.execute(
            select(PurchasingOrder.status, func.count(PurchasingOrder.id))
            .where(PurchasingOrder.target_warehouse_id == warehouse_id if warehouse_id else True)
            .group_by(PurchasingOrder.status)
        )
    }
    return {
        "items": [_order_read(order) for order in rows],
        "total": total,
        "page": page,
        "page_size": page_size,
        "status_counts": status_counts,
    }


@router.get("/orders/{order_id}")
def procurement_order_detail(order_id: int, db: Session = Depends(get_db)) -> dict[str, object]:
    return _order_read(_get_order(db, order_id))


@router.post("/orders", status_code=201)
def create_procurement_draft(
    payload: DraftOrderInput, db: Session = Depends(get_db)
) -> dict[str, object]:
    warehouse = db.get(Warehouse, payload.target_warehouse_id)
    if warehouse is None:
        raise HTTPException(status_code=404, detail="目标仓库不存在")
    products = {
        product.id: product
        for product in db.scalars(
            select(CommodityProduct).where(
                CommodityProduct.id.in_({item.product_id for item in payload.items})
            )
        )
    }
    if len(products) != len({item.product_id for item in payload.items}):
        raise HTTPException(status_code=422, detail="采购明细包含不存在的商品")
    if len(products) != len(payload.items):
        raise HTTPException(status_code=422, detail="同一采购单不能重复添加相同 SKU")
    order = PurchasingOrder(
        po_number=f"PO-{datetime.now(timezone.utc):%Y%m%d}-{uuid4().hex[:8].upper()}",
        supplier_name=payload.supplier_name.strip(),
        target_warehouse_id=warehouse.id,
        status="draft",
        total_amount=sum(
            (item.unit_price * item.quantity_ordered for item in payload.items), Decimal("0")
        ),
        shipping_fee=payload.shipping_fee,
        external_order_id=payload.external_order_id,
        tracking_number=payload.tracking_number,
        carrier_name=payload.carrier_name,
        operator=payload.operator,
        note=payload.note,
        items=[
            PurchasingOrderItem(
                product_id=item.product_id,
                supplier_sku_title=item.supplier_sku_title,
                supplier_product_url=item.supplier_product_url,
                quantity_ordered=item.quantity_ordered,
                unit_price=item.unit_price,
            )
            for item in payload.items
        ],
    )
    db.add(order)
    db.flush()
    _audit_transition(
        db,
        order,
        event_key="created",
        event_type="draft_created",
        from_status=None,
        to_status="draft",
        payload={"item_count": len(payload.items)},
    )
    db.commit()
    return _order_read(_get_order(db, order.id))


@router.post("/orders/{order_id}/submit")
def submit_procurement_order(order_id: int, db: Session = Depends(get_db)) -> dict[str, object]:
    order = _get_order(db, order_id, lock=True)
    if order.status == "ordered_unpaid" and any(
        event.event_key == "submit" for event in order.audit_events
    ):
        return _order_read(order)
    if order.status != "draft":
        raise HTTPException(status_code=409, detail="只有草稿采购单可以提交审核")
    previous_status = order.status
    order.status = "ordered_unpaid"
    _audit_transition(
        db,
        order,
        event_key="submit",
        event_type="submitted_for_review",
        from_status=previous_status,
        to_status=order.status,
    )
    db.commit()
    return _order_read(_get_order(db, order_id))


@router.post("/orders/{order_id}/record-order")
def record_supplier_order(
    order_id: int, payload: RecordOrderedInput, db: Session = Depends(get_db)
) -> dict[str, object]:
    order = _get_order(db, order_id, lock=True)
    external_order_id = payload.external_order_id.strip()
    if not external_order_id:
        raise HTTPException(status_code=422, detail="1688 订单号不能为空")
    previous_record = db.scalar(
        select(ProcurementOrderAudit).where(
            ProcurementOrderAudit.po_id == order_id,
            ProcurementOrderAudit.event_key == "record_order",
        )
    )
    if previous_record is not None:
        if previous_record.payload_json.get("external_order_id") == external_order_id:
            return _order_read(order)
        raise HTTPException(status_code=409, detail="此采购草稿已登记了另一张供应商订单")
    if order.status != "draft":
        raise HTTPException(status_code=409, detail="只有采购草稿可以登记供应商订单")
    if len({item.item_id for item in payload.items}) != len(payload.items):
        raise HTTPException(status_code=422, detail="同一采购明细不能重复提交")
    item_map = {item.id: item for item in order.items}
    if {item.item_id for item in payload.items} != set(item_map):
        raise HTTPException(status_code=422, detail="请为采购单中的每项商品填写实际数量和单价")
    for actual in payload.items:
        item = item_map.get(actual.item_id)
        if item is None:
            raise HTTPException(status_code=422, detail="采购明细不属于此采购单")
        mapping = item.procurement_mapping
        if mapping is not None and actual.quantity < mapping.moq:
            raise HTTPException(status_code=422, detail=f"{item.product.sku} 数量不能低于起订量 {mapping.moq}")
    if payload.ordered_at.tzinfo is None:
        ordered_at = payload.ordered_at.replace(tzinfo=timezone.utc)
    else:
        ordered_at = payload.ordered_at.astimezone(timezone.utc)
    actual_total = Decimal("0")
    for actual in payload.items:
        item = item_map[actual.item_id]
        item.quantity_ordered = actual.quantity
        item.unit_price = actual.unit_price
        actual_total += actual.unit_price * actual.quantity
        stock = _quantity_in_transit(db, order.target_warehouse_id, item.product_id)
        if stock is None:
            stock = InventoryStock(
                warehouse_id=order.target_warehouse_id,
                product_id=item.product_id,
                total_quantity=0,
                reserved_quantity=0,
                available_quantity=0,
                in_transit_quantity=0,
                safety_stock_min=0,
            )
            db.add(stock)
            db.flush()
        stock.in_transit_quantity += actual.quantity
    previous_status = order.status
    order.external_order_id = external_order_id
    order.ordered_at = ordered_at
    order.operator = payload.operator_name or order.operator
    if payload.note:
        order.note = payload.note if not order.note else f"{order.note}\n{payload.note}"
    order.total_amount = actual_total
    order.status = "pending_arrival"
    _audit_transition(
        db,
        order,
        event_key="record_order",
        event_type="supplier_order_recorded",
        from_status=previous_status,
        to_status=order.status,
        payload={
            "external_order_id": order.external_order_id,
            "ordered_at": ordered_at.isoformat(),
            "items": [
                {"item_id": item.id, "quantity": item.quantity_ordered, "unit_price": str(item.unit_price)}
                for item in order.items
            ],
        },
    )
    db.commit()
    return _order_read(_get_order(db, order_id))


@router.post("/orders/{order_id}/mark-paid")
def mark_procurement_order_paid(order_id: int, db: Session = Depends(get_db)) -> dict[str, object]:
    order = _get_order(db, order_id, lock=True)
    if order.status == "pending_arrival" and any(
        event.event_key == "mark_paid" for event in order.audit_events
    ):
        return _order_read(order)
    if order.status != "ordered_unpaid":
        raise HTTPException(status_code=409, detail="只有待审核采购单可以确认付款并转为在途")
    for item in order.items:
        stock = _quantity_in_transit(db, order.target_warehouse_id, item.product_id)
        if stock is None:
            stock = InventoryStock(
                warehouse_id=order.target_warehouse_id,
                product_id=item.product_id,
                total_quantity=0,
                reserved_quantity=0,
                available_quantity=0,
                in_transit_quantity=0,
                safety_stock_min=0,
            )
            db.add(stock)
            db.flush()
        stock.in_transit_quantity += item.quantity_ordered
    previous_status = order.status
    order.status = "pending_arrival"
    _audit_transition(
        db,
        order,
        event_key="mark_paid",
        event_type="legacy_paid_and_transit",
        from_status=previous_status,
        to_status=order.status,
    )
    db.commit()
    return _order_read(_get_order(db, order_id))


@router.post("/orders/{order_id}/arrived")
def mark_procurement_order_arrived(
    order_id: int, payload: ArrivalInput, db: Session = Depends(get_db)
) -> dict[str, object]:
    order = _get_order(db, order_id, lock=True)
    event_key = f"arrived:{payload.idempotency_key}"
    prior_event = db.scalar(
        select(ProcurementOrderAudit).where(
            ProcurementOrderAudit.po_id == order_id,
            ProcurementOrderAudit.event_key == event_key,
        )
    )
    if prior_event is not None:
        return _order_read(order)
    if order.status not in {"pending_arrival", "partially_received"}:
        raise HTTPException(status_code=409, detail="当前状态不能登记到货数量")
    if len({item.item_id for item in payload.items}) != len(payload.items):
        raise HTTPException(status_code=422, detail="同一明细不能重复提交")
    items = {item.id: item for item in order.items}
    for received in payload.items:
        item = items.get(received.item_id)
        if item is None:
            raise HTTPException(status_code=422, detail="到货明细不属于此采购单")
        remaining = item.quantity_ordered - item.quantity_received
        if received.quantity > remaining:
            raise HTTPException(status_code=409, detail=f"{item.product.sku} 到货数量超过未入库数量")
    # Existing schema tracks receipts but not a separate package-arrival quantity.
    # This endpoint preserves compatibility by moving arrived goods straight into stock.
    for received in payload.items:
        item = items[received.item_id]
        stock = _quantity_in_transit(db, order.target_warehouse_id, item.product_id)
        if stock is None or stock.in_transit_quantity < received.quantity:
            raise HTTPException(status_code=409, detail=f"{item.product.sku} 在途数量不足，请检查库存")
        stock.in_transit_quantity -= received.quantity
        receive_stock(
            db,
            warehouse_id=order.target_warehouse_id,
            product_id=item.product_id,
            quantity=received.quantity,
            transaction_type="采购入库",
            unit_cost=item.unit_price,
            reference_no=order.po_number,
            remarks=f"采购单 {order.po_number} 到货验收",
            operator_name=order.operator,
        )
        item.quantity_received += received.quantity
    previous_status = order.status
    order.status = (
        "completed"
        if all(item.quantity_received == item.quantity_ordered for item in order.items)
        else "partially_received"
    )
    _audit_transition(
        db,
        order,
        event_key=event_key,
        event_type="receipt_recorded",
        from_status=previous_status,
        to_status=order.status,
        payload={"items": [{"item_id": item.item_id, "quantity": item.quantity} for item in payload.items]},
    )
    db.commit()
    return _order_read(_get_order(db, order_id))


@router.post("/orders/{order_id}/receive")
def receive_procurement_order(
    order_id: int, payload: ReceiptInput, db: Session = Depends(get_db)
) -> dict[str, object]:
    order = _get_order(db, order_id, lock=True)
    event_key = f"receive:{payload.idempotency_key}"
    prior_event = db.scalar(
        select(ProcurementOrderAudit).where(
            ProcurementOrderAudit.po_id == order_id,
            ProcurementOrderAudit.event_key == event_key,
        )
    )
    if prior_event is not None:
        return _order_read(order)
    if order.status not in {"pending_arrival", "partially_received"}:
        raise HTTPException(status_code=409, detail="当前采购单不能验收入库")
    item_map = {item.id: item for item in order.items}
    quantities = (
        payload.items
        if payload.items is not None
        else [
            ReceiptItemInput(item_id=item.id, quantity=item.quantity_ordered - item.quantity_received)
            for item in order.items
            if item.quantity_ordered > item.quantity_received
        ]
    )
    if not quantities:
        raise HTTPException(status_code=409, detail="采购单没有待入库商品")
    if len({item.item_id for item in quantities}) != len(quantities):
        raise HTTPException(status_code=422, detail="同一明细不能重复提交")
    for receipt in quantities:
        item = item_map.get(receipt.item_id)
        if item is None:
            raise HTTPException(status_code=422, detail="入库明细不属于此采购单")
        if receipt.quantity > item.quantity_ordered - item.quantity_received:
            raise HTTPException(status_code=409, detail=f"{item.product.sku} 实收数量超过未入库数量")
        if not (receipt.shelf_code or payload.shelf_code or "").strip():
            raise HTTPException(status_code=422, detail=f"{item.product.sku} 需要填写货架位")
        stock = _quantity_in_transit(db, order.target_warehouse_id, item.product_id)
        if stock is None or stock.in_transit_quantity < receipt.quantity:
            raise HTTPException(status_code=409, detail=f"{item.product.sku} 在途数量不足，请检查库存")
    for receipt in quantities:
        item = item_map[receipt.item_id]
        zone_name = (receipt.zone_name or payload.zone_name).strip()
        shelf_code = (receipt.shelf_code or payload.shelf_code or "").strip()
        location = db.scalar(
            select(WarehouseLocation).where(
                WarehouseLocation.warehouse_id == order.target_warehouse_id,
                WarehouseLocation.zone_name == zone_name,
                WarehouseLocation.shelf_code == shelf_code,
            )
        )
        if location is None:
            location = WarehouseLocation(
                warehouse_id=order.target_warehouse_id,
                zone_name=zone_name,
                shelf_code=shelf_code,
            )
            db.add(location)
            db.flush()
        stock = _quantity_in_transit(db, order.target_warehouse_id, item.product_id)
        assert stock is not None
        stock.in_transit_quantity -= receipt.quantity
        stock.location_id = location.id
        receive_stock(
            db,
            warehouse_id=order.target_warehouse_id,
            product_id=item.product_id,
            quantity=receipt.quantity,
            transaction_type="采购入库",
            unit_cost=item.unit_price,
            reference_no=order.po_number,
            remarks=payload.remarks or f"采购单 {order.po_number} 验货入库至 {zone_name} / {shelf_code}",
            operator_name=payload.operator_name or order.operator,
            location_id=location.id,
        )
        item.quantity_received += receipt.quantity
    previous_status = order.status
    order.status = (
        "completed"
        if all(item.quantity_received == item.quantity_ordered for item in order.items)
        else "partially_received"
    )
    _audit_transition(
        db,
        order,
        event_key=event_key,
        event_type="inventory_received",
        from_status=previous_status,
        to_status=order.status,
        payload={"items": [{"item_id": item.item_id, "quantity": item.quantity} for item in quantities]},
    )
    db.commit()
    return _order_read(_get_order(db, order_id))


@router.post("/orders/{order_id}/reconcile")
def reconcile_procurement_order(order_id: int, db: Session = Depends(get_db)) -> dict[str, object]:
    order = _get_order(db, order_id, lock=True)
    if order.status == "reconciled":
        return _order_read(order)
    if order.status != "completed":
        raise HTTPException(status_code=409, detail="只有全部商品已入库的采购单可以对账完成")
    previous_status = order.status
    order.status = "reconciled"
    order.reconciled_at = datetime.now(timezone.utc)
    _audit_transition(
        db,
        order,
        event_key="reconcile",
        event_type="inventory_reconciled",
        from_status=previous_status,
        to_status=order.status,
    )
    db.commit()
    return _order_read(_get_order(db, order_id))


@router.post("/orders/{order_id}/cancel")
def cancel_procurement_order(order_id: int, db: Session = Depends(get_db)) -> dict[str, object]:
    order = _get_order(db, order_id, lock=True)
    if order.status == "cancelled":
        return _order_read(order)
    if order.status not in {"draft", "ordered_unpaid", "pending_arrival"}:
        raise HTTPException(status_code=409, detail="仅未入库的草稿、待审核或在途采购单可以作废")
    if order.status == "pending_arrival":
        for item in order.items:
            stock = _quantity_in_transit(db, order.target_warehouse_id, item.product_id)
            if stock is None or stock.in_transit_quantity < item.quantity_ordered:
                raise HTTPException(status_code=409, detail=f"{item.product.sku} 在途数量不足，不能安全作废")
            stock.in_transit_quantity -= item.quantity_ordered
    previous_status = order.status
    order.status = "cancelled"
    _audit_transition(
        db,
        order,
        event_key="cancel",
        event_type="cancelled",
        from_status=previous_status,
        to_status=order.status,
    )
    db.commit()
    return _order_read(_get_order(db, order_id))
