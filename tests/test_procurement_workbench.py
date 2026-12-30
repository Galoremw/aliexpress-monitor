from decimal import Decimal

from sqlalchemy import select

from app.db.models import (
    CommodityProduct,
    InventoryStock,
    InventoryTransaction,
    PurchasingOrder,
    PurchasingOrderItem,
    Warehouse,
    WarehouseLocation,
)


def seed_procurement(db_session, *, quantity=6):
    warehouse = Warehouse(code="WH_TX", name="塘厦默认仓库", is_default=True)
    product = CommodityProduct(
        sku="TX-PROC-001",
        name_zh="采购工作台测试商品",
        name_en="Procurement test item",
        cost_price=Decimal("3.2500"),
    )
    db_session.add_all([warehouse, product])
    db_session.flush()
    order = PurchasingOrder(
        po_number="PO-TEST-001",
        supplier_name="深圳工厂",
        target_warehouse_id=warehouse.id,
        status="pending_arrival",
        total_amount=Decimal("19.50"),
        shipping_fee=Decimal("4.00"),
        tracking_number="SF1234567890",
        carrier_name="顺丰",
        operator="小林",
        items=[
            PurchasingOrderItem(
                product_id=product.id,
                quantity_ordered=quantity,
                unit_price=Decimal("3.2500"),
            )
        ],
    )
    stock = InventoryStock(
        warehouse_id=warehouse.id,
        product_id=product.id,
        total_quantity=2,
        reserved_quantity=0,
        available_quantity=2,
        in_transit_quantity=quantity,
        safety_stock_min=0,
    )
    db_session.add_all([order, stock])
    db_session.commit()
    db_session.refresh(order)
    return warehouse, product, order, stock


def test_procurement_page_uses_standalone_workbench(client, db_session):
    seed_procurement(db_session)
    response = client.get("/procurement")

    assert response.status_code == 200
    assert "采购工作台" in response.text
    assert "/static/procurement.js" in response.text
    assert "待入库" in response.text


def test_procurement_filters_metrics_and_order_creation(client, db_session):
    warehouse, product, existing, _ = seed_procurement(db_session)

    listing = client.get(
        "/api/procurement/orders",
        params={"tab": "transit", "keyword": "TX-PROC-001", "warehouse_id": warehouse.id},
    )
    assert listing.status_code == 200, listing.text
    assert listing.json()["total"] == 1
    assert listing.json()["items"][0]["po_number"] == existing.po_number
    assert listing.json()["items"][0]["items"][0]["sku"] == product.sku
    assert Decimal(listing.json()["items"][0]["procurement_total"]) == Decimal("23.50")

    summary = client.get("/api/procurement/summary", params={"warehouse_id": warehouse.id})
    assert summary.status_code == 200, summary.text
    assert Decimal(summary.json()["in_transit_total"]) == Decimal("23.50")
    assert summary.json()["waiting_item_quantity"] == 6

    created = client.post(
        "/api/procurement/orders",
        json={
            "supplier_name": "东莞配件档口",
            "target_warehouse_id": warehouse.id,
            "operator": "小林",
            "shipping_fee": 5,
            "items": [
                {
                    "product_id": product.id,
                    "supplier_sku_title": "黑色",
                    "quantity_ordered": 3,
                    "unit_price": 2.5,
                }
            ],
        },
    )
    assert created.status_code == 201, created.text
    assert created.json()["status"] == "draft"
    assert Decimal(created.json()["total_amount"]) == Decimal("7.50")
    assert Decimal(created.json()["procurement_total"]) == Decimal("12.50")

    submitted = client.post(f"/api/procurement/orders/{created.json()['id']}/submit")
    assert submitted.status_code == 200, submitted.text
    assert submitted.json()["status"] == "ordered_unpaid"
    paid = client.post(f"/api/procurement/orders/{created.json()['id']}/mark-paid")
    assert paid.status_code == 200, paid.text
    assert paid.json()["status"] == "pending_arrival"
    stock = db_session.scalar(
        select(InventoryStock).where(
            InventoryStock.warehouse_id == warehouse.id,
            InventoryStock.product_id == product.id,
        )
    )
    assert stock.in_transit_quantity == 9


def test_partial_receipt_updates_real_inventory_and_ledger_atomically(client, db_session):
    warehouse, product, order, _ = seed_procurement(db_session)
    item = order.items[0]

    received = client.post(
        f"/api/procurement/orders/{order.id}/receive",
        json={
            "items": [{
                "item_id": item.id,
                "quantity": 4,
                "zone_name": "A区",
                "shelf_code": "A-01-03",
            }],
            "operator_name": "验收员甲",
            "remarks": "外箱完好",
        },
    )
    assert received.status_code == 200, received.text
    assert received.json()["status"] == "partially_received"
    assert received.json()["items"][0]["quantity_received"] == 4

    stock = db_session.scalar(
        select(InventoryStock).where(
            InventoryStock.warehouse_id == warehouse.id,
            InventoryStock.product_id == product.id,
        )
    )
    assert (stock.total_quantity, stock.available_quantity, stock.in_transit_quantity) == (6, 6, 2)
    location = db_session.scalar(
        select(WarehouseLocation).where(
            WarehouseLocation.warehouse_id == warehouse.id,
            WarehouseLocation.shelf_code == "A-01-03",
        )
    )
    ledger = db_session.scalars(
        select(InventoryTransaction).where(InventoryTransaction.reference_no == order.po_number)
    ).all()
    assert location is not None
    assert stock.location_id == location.id
    assert len(ledger) == 1
    assert (ledger[0].quantity_change, ledger[0].quantity_before, ledger[0].quantity_after) == (4, 2, 6)
    assert ledger[0].location_id == location.id
    assert ledger[0].operator_name == "验收员甲"
    assert ledger[0].remarks == "外箱完好"

    final_receipt = client.post(
        f"/api/procurement/orders/{order.id}/receive",
        json={
            "items": [{"item_id": item.id, "quantity": 2}],
            "zone_name": "A区",
            "shelf_code": "A-01-03",
        },
    )
    assert final_receipt.status_code == 200, final_receipt.text
    assert final_receipt.json()["status"] == "completed"
    assert db_session.scalar(
        select(InventoryStock).where(InventoryStock.product_id == product.id)
    ).in_transit_quantity == 0
    assert len(
        db_session.scalars(
            select(InventoryTransaction).where(InventoryTransaction.reference_no == order.po_number)
        ).all()
    ) == 2


def test_receipt_validation_rolls_back_and_cancel_removes_transit(client, db_session):
    warehouse, product, order, _ = seed_procurement(db_session)
    item = order.items[0]

    invalid = client.post(
        f"/api/procurement/orders/{order.id}/receive",
        json={
            "items": [{"item_id": item.id, "quantity": 7}],
            "zone_name": "A区",
            "shelf_code": "A-01-03",
        },
    )
    assert invalid.status_code == 409
    db_session.expire_all()
    stock = db_session.scalar(select(InventoryStock).where(InventoryStock.product_id == product.id))
    assert (stock.total_quantity, stock.available_quantity, stock.in_transit_quantity) == (2, 2, 6)
    assert db_session.scalar(select(InventoryTransaction).where(InventoryTransaction.reference_no == order.po_number)) is None

    cancelled = client.post(f"/api/procurement/orders/{order.id}/cancel")
    assert cancelled.status_code == 200, cancelled.text
    assert cancelled.json()["status"] == "cancelled"
    db_session.expire_all()
    stock = db_session.scalar(select(InventoryStock).where(InventoryStock.product_id == product.id))
    assert stock.in_transit_quantity == 0

