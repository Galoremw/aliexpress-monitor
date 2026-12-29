"""ERP listing draft and inventory APIs."""

from datetime import datetime, timezone
from decimal import Decimal, InvalidOperation
from typing import Any
from urllib.parse import parse_qs

from fastapi import APIRouter, Depends, HTTPException, Request, status
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.auth import require_authenticated
from app.db.models import ErpStock, ErpStockTransaction, Product, ProductListingDraft
from app.db.session import get_db


router = APIRouter(prefix="/api/erp", dependencies=[Depends(require_authenticated)])


class QuickAdjustInput(BaseModel):
    new_quantity: int = Field(ge=0)
    remarks: str = Field(min_length=1, max_length=500)


class LocationInput(BaseModel):
    location: str = Field(max_length=64)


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
    if draft is None:
        draft = ProductListingDraft(product_id=product_id, status="DRAFT")
        db.add(draft)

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
        else:
            draft.carton_name = str(value).strip()[:64] if value not in (None, "") else None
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
        "status": draft.status,
        "updated_at": draft.updated_at,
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


from fastapi import Query
from sqlalchemy.orm import joinedload, selectinload
from app.db.models import PurchasingOrder, PurchasingOrderItem
from app.services.procurement import receive_purchasing_order

def _order_read(order: PurchasingOrder) -> dict[str, object]:
    return {
        "id": order.id,
        "po_number": order.po_number,
        "supplier_name": order.supplier_name,
        "source_platform": order.source_platform,
        "target_warehouse_id": order.target_warehouse_id,
        "target_warehouse_code": order.target_warehouse.code if order.target_warehouse else None,
        "status": order.status,
        "total_amount": float(order.total_amount),
        "shipping_fee": float(order.shipping_fee),
        "external_order_id": order.external_order_id,
        "tracking_number": order.tracking_number,
        "carrier_name": order.carrier_name,
        "created_at": order.created_at,
        "items": [
            {
                "id": item.id,
                "product_id": item.product_id,
                "quantity": item.quantity_ordered,
                "unit_price": float(item.unit_price),
            }
            for item in order.items
        ],
    }

@router.get("/procurement/orders")
def erp_procurement_orders(
    status_filter: str | None = Query(default=None, alias="status", max_length=32),
    limit: int = Query(default=250, ge=1, le=500),
    offset: int = Query(default=0, ge=0),
    db: Session = Depends(get_db),
) -> list[dict[str, object]]:
    statement = select(PurchasingOrder).options(
        joinedload(PurchasingOrder.target_warehouse),
        selectinload(PurchasingOrder.items),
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