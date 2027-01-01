"""Inventory operations for the self-hosted ERP data foundation."""

from dataclasses import dataclass
from decimal import Decimal, InvalidOperation
from typing import Any

from sqlalchemy import Select, func, select
from sqlalchemy.orm import Session, joinedload

from app.db.models import (
    CommodityProduct,
    InventoryStock,
    InventoryTransaction,
    OnlineListing,
    WarehouseLocation,
)


RECEIPT_TYPES = {"3D打印入库", "采购入库"}


@dataclass
class ActiveInventoryReconciliationPlan:
    """A reviewable plan to retain only positive stock for selling variant SKUs."""

    active_skus: set[str]
    stock_ids_to_delete: list[int]
    zero_stock_rows_to_delete: int
    non_selling_rows_to_delete: int
    profile_updates: list[tuple[CommodityProduct, dict[str, Any]]]
    incomplete_profile_skus: list[str]
    retained_stock_row_count: int
    retained_skus: set[str]
    total_quantity: int
    available_quantity: int
    reserved_quantity: int
    in_transit_quantity: int

    def summary(self) -> dict[str, Any]:
        return {
            "selling_variant_sku_count": len(self.active_skus),
            "retained_sku_count": len(self.retained_skus),
            "retained_stock_row_count": self.retained_stock_row_count,
            "zero_stock_rows_to_delete": self.zero_stock_rows_to_delete,
            "non_selling_rows_to_delete": self.non_selling_rows_to_delete,
            "stock_rows_to_delete": len(self.stock_ids_to_delete),
            "product_profiles_to_update": len(self.profile_updates),
            "incomplete_profile_skus": self.incomplete_profile_skus,
            "total_quantity": self.total_quantity,
            "available_quantity": self.available_quantity,
            "reserved_quantity": self.reserved_quantity,
            "in_transit_quantity": self.in_transit_quantity,
        }


def selling_variant_profiles(db: Session) -> dict[str, dict[str, Any]]:
    """Return selling variant SKUs and safe profile fallbacks from newest listings."""
    listings = db.scalars(
        select(OnlineListing)
        .where(OnlineListing.status == "SELLING")
        .order_by(OnlineListing.updated_at.desc(), OnlineListing.id.desc())
    )
    profiles: dict[str, dict[str, Any]] = {}
    for listing in listings:
        variants = listing.variants_json if isinstance(listing.variants_json, list) else []
        for variant in variants:
            if not isinstance(variant, dict):
                continue
            sku = str(variant.get("sku_code") or variant.get("sku") or "").strip()
            if not sku:
                continue
            profile = profiles.setdefault(sku, {})
            title = str(listing.title or "").strip()
            image_url = str(listing.image_url or "").strip()
            if title and not profile.get("name_zh"):
                profile["name_zh"] = title[:255]
            if image_url and not profile.get("image_url"):
                profile["image_url"] = image_url
            raw_cost = variant.get("supply_cost") or variant.get("supply_price")
            try:
                cost_price = Decimal(str(raw_cost)) if raw_cost not in (None, "") else None
            except (InvalidOperation, TypeError, ValueError):
                cost_price = None
            if cost_price is not None and cost_price > 0 and not profile.get("cost_price"):
                profile["cost_price"] = cost_price
    return profiles


def plan_active_inventory_reconciliation(
    db: Session, *, warehouse_id: int | None = None
) -> ActiveInventoryReconciliationPlan:
    """Plan deletion of zero/non-selling rows and fill missing active SKU profile fields."""
    profiles = selling_variant_profiles(db)
    active_skus = set(profiles)
    stocks = list(
        db.scalars(
            select(InventoryStock).options(joinedload(InventoryStock.product)).order_by(
                InventoryStock.id
            )
        )
    )
    if warehouse_id is not None:
        stocks = [stock for stock in stocks if stock.warehouse_id == warehouse_id]
    stock_ids_to_delete: list[int] = []
    zero_rows = 0
    non_selling_rows = 0
    retained: list[InventoryStock] = []
    for stock in stocks:
        if stock.total_quantity <= 0:
            stock_ids_to_delete.append(stock.id)
            zero_rows += 1
        elif stock.product.sku not in active_skus:
            stock_ids_to_delete.append(stock.id)
            non_selling_rows += 1
        else:
            retained.append(stock)

    updates: list[tuple[CommodityProduct, dict[str, Any]]] = []
    incomplete: list[str] = []
    products_by_sku = {stock.product.sku: stock.product for stock in retained}
    for sku, product in products_by_sku.items():
        profile = profiles[sku]
        changes: dict[str, Any] = {}
        if not product.name_zh.strip() or product.name_zh.strip() == product.sku:
            if profile.get("name_zh"):
                changes["name_zh"] = profile["name_zh"]
        if product.cost_price <= 0 and profile.get("cost_price"):
            changes["cost_price"] = profile["cost_price"]
        if not product.gallery_json and profile.get("image_url"):
            changes["gallery_json"] = [profile["image_url"]]
        if changes:
            updates.append((product, changes))
        resulting_name = changes.get("name_zh", product.name_zh)
        resulting_cost = changes.get("cost_price", product.cost_price)
        resulting_gallery = changes.get("gallery_json", product.gallery_json)
        if (
            not resulting_name.strip()
            or resulting_name.strip() == sku
            or resulting_cost <= 0
            or not resulting_gallery
        ):
            incomplete.append(sku)

    return ActiveInventoryReconciliationPlan(
        active_skus=active_skus,
        stock_ids_to_delete=stock_ids_to_delete,
        zero_stock_rows_to_delete=zero_rows,
        non_selling_rows_to_delete=non_selling_rows,
        profile_updates=updates,
        incomplete_profile_skus=sorted(incomplete),
        retained_stock_row_count=len(retained),
        retained_skus={stock.product.sku for stock in retained},
        total_quantity=sum(stock.total_quantity for stock in retained),
        available_quantity=sum(stock.available_quantity for stock in retained),
        reserved_quantity=sum(stock.reserved_quantity for stock in retained),
        in_transit_quantity=sum(stock.in_transit_quantity for stock in retained),
    )


def apply_active_inventory_reconciliation(
    db: Session, plan: ActiveInventoryReconciliationPlan
) -> None:
    """Apply a previously reviewed reconciliation plan without committing the session."""
    for product, changes in plan.profile_updates:
        for field, value in changes.items():
            setattr(product, field, value)
    if plan.stock_ids_to_delete:
        db.query(InventoryStock).filter(InventoryStock.id.in_(plan.stock_ids_to_delete)).delete(
            synchronize_session=False
        )
    db.flush()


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
        statement = statement.where(func.lower(CommodityProduct.sku) == sku.strip().lower())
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
