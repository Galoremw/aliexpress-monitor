"""Purchasing order receipt operations backed by inventory transactions."""

from sqlalchemy import select
from sqlalchemy.orm import Session, selectinload

from app.db.models import InventoryStock, PurchasingOrder
from app.services.inventory import receive_stock


def receive_purchasing_order(
    db: Session, *, po_id: int, operator_name: str | None = None
) -> PurchasingOrder:
    """Receive all remaining units of a paid order; repeated calls are idempotent."""
    order = db.scalar(
        select(PurchasingOrder)
        .where(PurchasingOrder.id == po_id)
        .options(selectinload(PurchasingOrder.items))
        .with_for_update()
        .execution_options(populate_existing=True)
    )
    if order is None:
        raise LookupError("采购单不存在")
    if order.status not in {"pending_arrival", "partially_received", "completed"}:
        raise ValueError("仅待到货或部分收货的已付款采购单可办理入库")

    for item in order.items:
        quantity = item.quantity_ordered - item.quantity_received
        if quantity <= 0:
            continue
        stock = db.scalar(
            select(InventoryStock)
            .where(
                InventoryStock.warehouse_id == order.target_warehouse_id,
                InventoryStock.product_id == item.product_id,
            )
            .with_for_update()
        )
        if stock is None or stock.in_transit_quantity < quantity:
            raise ValueError("采购单数量超过已登记的在途库存")
        stock.in_transit_quantity -= quantity
        receive_stock(
            db,
            warehouse_id=order.target_warehouse_id,
            product_id=item.product_id,
            quantity=quantity,
            transaction_type="采购入库",
            unit_cost=item.unit_price,
            reference_no=order.po_number,
            remarks=f"采购单 {order.po_number} 明细 {item.id} 入库",
            operator_name=operator_name or order.operator,
        )
        item.quantity_received += quantity

    order.status = "completed"
    db.flush()
    return order
