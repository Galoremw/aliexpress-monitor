"""Inventory operations for the self-hosted ERP data foundation."""

from decimal import Decimal

from sqlalchemy import Select, select
from sqlalchemy.orm import Session

from app.db.models import (
    CommodityProduct,
    InventoryStock,
    InventoryTransaction,
    WarehouseLocation,
)


RECEIPT_TYPES = {"3D打印入库", "采购入库"}


def search_commodity_products(
    db: Session,
    *,
    keyword: str | None = None,
    sku: str | None = None,
    product_type: str | None = None,
    filament_type: str | None = None,
    min_length_mm: Decimal | None = None,
    max_length_mm: Decimal | None = None,
    min_weight_g: Decimal | None = None,
    max_weight_g: Decimal | None = None,
) -> list[CommodityProduct]:
    """Filter products across SKU, bilingual name, type, material, and 3D dimensions."""
    statement: Select[tuple[CommodityProduct]] = select(CommodityProduct)
    if sku:
        statement = statement.where(CommodityProduct.sku == sku)
    if keyword:
        pattern = f"%{keyword.strip()}%"
        statement = statement.where(
            CommodityProduct.name_zh.ilike(pattern)
            | CommodityProduct.name_en.ilike(pattern)
            | CommodityProduct.sku.ilike(pattern)
        )
    if product_type:
        statement = statement.where(CommodityProduct.product_type == product_type)
    if filament_type:
        statement = statement.where(CommodityProduct.filament_type.ilike(f"%{filament_type}%"))
    if min_length_mm is not None:
        statement = statement.where(CommodityProduct.length_mm >= min_length_mm)
    if max_length_mm is not None:
        statement = statement.where(CommodityProduct.length_mm <= max_length_mm)
    if min_weight_g is not None:
        statement = statement.where(CommodityProduct.net_weight_g >= min_weight_g)
    if max_weight_g is not None:
        statement = statement.where(CommodityProduct.net_weight_g <= max_weight_g)
    return list(db.scalars(statement.order_by(CommodityProduct.sku)))


def get_or_create_stock(
    db: Session,
    *,
    warehouse_id: int,
    product_id: int,
    location_id: int | None = None,
) -> InventoryStock:
    stock = _lock_stock(db, warehouse_id=warehouse_id, product_id=product_id)
    if stock is None:
        if location_id is not None:
            location = db.get(WarehouseLocation, location_id)
            if location is None or location.warehouse_id != warehouse_id:
                raise ValueError("stock location must belong to the selected warehouse")
        stock = InventoryStock(
            warehouse_id=warehouse_id,
            product_id=product_id,
            location_id=location_id,
            total_quantity=0,
            reserved_quantity=0,
            available_quantity=0,
            in_transit_quantity=0,
            safety_stock_min=0,
        )
        db.add(stock)
        db.flush()
    return stock


def receive_stock(
    db: Session,
    *,
    warehouse_id: int,
    product_id: int,
    quantity: int,
    transaction_type: str = "3D打印入库",
    unit_cost: Decimal | None = None,
    reference_no: str | None = None,
    remarks: str | None = None,
    operator_name: str | None = None,
    location_id: int | None = None,
) -> InventoryTransaction:
    if transaction_type not in RECEIPT_TYPES:
        raise ValueError(f"unsupported receipt transaction type: {transaction_type}")
    if quantity <= 0:
        raise ValueError("receipt quantity must be positive")
    stock = get_or_create_stock(
        db, warehouse_id=warehouse_id, product_id=product_id, location_id=location_id
    )
    before = stock.total_quantity
    stock.total_quantity += quantity
    stock.available_quantity += quantity
    db.flush()
    return _record_transaction(
        db,
        stock=stock,
        transaction_type=transaction_type,
        quantity_change=quantity,
        quantity_before=before,
        quantity_after=stock.total_quantity,
        unit_cost=unit_cost,
        reference_no=reference_no,
        remarks=remarks,
        operator_name=operator_name,
    )


def reserve_order_stock(
    db: Session, *, warehouse_id: int, product_id: int, quantity: int
) -> InventoryStock:
    """Reserve available stock for a full-managed order."""
    if quantity <= 0:
        raise ValueError("reservation quantity must be positive")
    stock = _lock_stock(db, warehouse_id=warehouse_id, product_id=product_id)
    if stock is None or stock.available_quantity < quantity:
        raise ValueError("insufficient available stock")
    stock.reserved_quantity += quantity
    stock.available_quantity -= quantity
    db.flush()
    return stock


def ship_reserved_order(
    db: Session,
    *,
    warehouse_id: int,
    product_id: int,
    quantity: int,
    reference_no: str,
    unit_cost: Decimal | None = None,
    remarks: str | None = None,
    operator_name: str | None = None,
) -> InventoryTransaction:
    if quantity <= 0:
        raise ValueError("shipment quantity must be positive")
    stock = _lock_stock(db, warehouse_id=warehouse_id, product_id=product_id)
    if stock is None or stock.reserved_quantity < quantity:
        raise ValueError("shipment quantity exceeds reserved stock")
    before = stock.total_quantity
    stock.total_quantity -= quantity
    stock.reserved_quantity -= quantity
    # Available stock is unchanged: the reserved units leave the warehouse.
    db.flush()
    return _record_transaction(
        db,
        stock=stock,
        transaction_type="订单出库",
        quantity_change=-quantity,
        quantity_before=before,
        quantity_after=stock.total_quantity,
        unit_cost=unit_cost,
        reference_no=reference_no,
        remarks=remarks,
        operator_name=operator_name,
    )


def write_off_stock(
    db: Session,
    *,
    warehouse_id: int,
    product_id: int,
    quantity: int,
    reference_no: str | None = None,
    remarks: str | None = None,
    operator_name: str | None = None,
) -> InventoryTransaction:
    if quantity <= 0:
        raise ValueError("write-off quantity must be positive")
    stock = _lock_stock(db, warehouse_id=warehouse_id, product_id=product_id)
    if stock is None or stock.available_quantity < quantity:
        raise ValueError("write-off quantity exceeds available stock")
    before = stock.total_quantity
    stock.total_quantity -= quantity
    stock.available_quantity -= quantity
    db.flush()
    return _record_transaction(
        db,
        stock=stock,
        transaction_type="报损",
        quantity_change=-quantity,
        quantity_before=before,
        quantity_after=stock.total_quantity,
        reference_no=reference_no,
        remarks=remarks,
        operator_name=operator_name,
    )


def adjust_stock(
    db: Session,
    *,
    warehouse_id: int,
    product_id: int,
    quantity_change: int,
    reference_no: str | None = None,
    remarks: str | None = None,
    operator_name: str | None = None,
) -> InventoryTransaction:
    if quantity_change == 0:
        raise ValueError("inventory adjustment must be non-zero")
    stock = _lock_stock(db, warehouse_id=warehouse_id, product_id=product_id)
    if quantity_change < 0 and (stock is None or stock.available_quantity < -quantity_change):
        raise ValueError("adjustment cannot remove reserved stock")
    if stock is None:
        stock = get_or_create_stock(db, warehouse_id=warehouse_id, product_id=product_id)
    before = stock.total_quantity
    stock.total_quantity += quantity_change
    stock.available_quantity += quantity_change
    db.flush()
    return _record_transaction(
        db,
        stock=stock,
        transaction_type="盘点调整",
        quantity_change=quantity_change,
        quantity_before=before,
        quantity_after=stock.total_quantity,
        reference_no=reference_no,
        remarks=remarks,
        operator_name=operator_name,
    )


def find_low_stock(db: Session, *, warehouse_id: int | None = None) -> list[InventoryStock]:
    """Return stock rows at or below their configured available-stock minimum."""
    statement = select(InventoryStock).where(
        InventoryStock.available_quantity <= InventoryStock.safety_stock_min
    )
    if warehouse_id is not None:
        statement = statement.where(InventoryStock.warehouse_id == warehouse_id)
    return list(db.scalars(statement.order_by(InventoryStock.available_quantity)))


def find_out_of_stock(db: Session, *, warehouse_id: int | None = None) -> list[InventoryStock]:
    statement = select(InventoryStock).where(InventoryStock.available_quantity == 0)
    if warehouse_id is not None:
        statement = statement.where(InventoryStock.warehouse_id == warehouse_id)
    return list(db.scalars(statement.order_by(InventoryStock.product_id)))


def _record_transaction(
    db: Session,
    *,
    stock: InventoryStock,
    transaction_type: str,
    quantity_change: int,
    quantity_before: int,
    quantity_after: int,
    unit_cost: Decimal | None = None,
    reference_no: str | None = None,
    remarks: str | None = None,
    operator_name: str | None = None,
) -> InventoryTransaction:
    transaction = InventoryTransaction(
        product_id=stock.product_id,
        warehouse_id=stock.warehouse_id,
        location_id=stock.location_id,
        transaction_type=transaction_type,
        quantity_change=quantity_change,
        quantity_before=quantity_before,
        quantity_after=quantity_after,
        unit_cost=unit_cost,
        reference_no=reference_no,
        remarks=remarks,
        operator_name=operator_name,
    )
    db.add(transaction)
    db.flush()
    return transaction


def _lock_stock(
    db: Session, *, warehouse_id: int, product_id: int
) -> InventoryStock | None:
    return db.scalar(
        select(InventoryStock)
        .where(
            InventoryStock.warehouse_id == warehouse_id,
            InventoryStock.product_id == product_id,
        )
        .with_for_update()
    )
