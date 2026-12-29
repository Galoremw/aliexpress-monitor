"""Read APIs for the ERP workbench and the purchasing receipt action."""

from decimal import Decimal

from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy import func, select
from sqlalchemy.orm import Session, joinedload, selectinload

from app.core.auth import require_authenticated
from app.db.models import (
    CommodityProduct,
    InventoryStock,
    InventoryTransaction,
    PurchasingOrder,
    PurchasingOrderItem,
    Warehouse,
)
from app.db.session import get_db
from app.services.inventory import search_commodity_products
from app.services.procurement import receive_purchasing_order


router = APIRouter(prefix="/api/erp", dependencies=[Depends(require_authenticated)])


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
        selectinload(PurchasingOrder.items)
        .joinedload(PurchasingOrderItem.product),
    )
    if status_filter:
        statement = statement.where(PurchasingOrder.status == status_filter)
    orders = db.scalars(
        statement.order_by(PurchasingOrder.created_at.desc(), PurchasingOrder.id.desc())
        .offset(offset)
        .limit(limit)
    ).unique()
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
        "warehouse_name": order.target_warehouse.name,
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
                "sku": item.product.sku,
                "product_name": item.product.name_zh,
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
