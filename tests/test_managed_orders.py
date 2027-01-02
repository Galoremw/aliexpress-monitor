from decimal import Decimal

from app.db.models import CommodityProduct, ManagedSalesOrder, ManagedSalesOrderItem


def managed_order_payload(*, quantity=2, supply_price=10):
    return {
        "source_url": "https://gsp.aliexpress.com/seller/order/list",
        "orders": [
            {
                "order_number": "JIT-ORDER-1001",
                "order_type": "jit",
                "platform_created_at": "2026-12-30T09:30:00+08:00",
                "fulfillment_deadline_at": "2026-12-31T12:00:00+08:00",
                "fulfillment_deadline_text": "剩余 1 天 2 小时",
                "store_name": "Galore Store",
                "fulfillment_status": "待揽收",
                "items": [
                    {
                        "merchant_sku": "sku-001",
                        "item_title": "Demo product",
                        "unit_supply_price": supply_price,
                        "quantity": quantity,
                    }
                ],
            }
        ],
    }


def test_managed_orders_sync_is_idempotent_and_calculates_sku_margin(client, db_session):
    db_session.add(
        CommodityProduct(sku="SKU-001", name_zh="演示 SKU", cost_price=Decimal("3.0000"))
    )
    db_session.commit()

    first = client.post("/api/managed-orders/sync", json=managed_order_payload())
    assert first.status_code == 200, first.text
    assert first.json()["created_count"] == 1
    assert first.json()["item_count"] == 1
    assert first.json()["unmatched_cost_count"] == 0

    item = db_session.query(ManagedSalesOrderItem).one()
    assert item.unit_cost == Decimal("3.0000")
    assert item.unit_gross_profit == Decimal("7.0000")
    assert item.gross_profit == Decimal("14.0000")
    assert item.gross_margin_rate == Decimal("70.0000")

    second = client.post(
        "/api/managed-orders/sync",
        json=managed_order_payload(quantity=3, supply_price=12),
    )
    assert second.status_code == 200, second.text
    assert second.json()["created_count"] == 0
    assert second.json()["updated_count"] == 1
    assert db_session.query(ManagedSalesOrder).count() == 1
    assert db_session.query(ManagedSalesOrderItem).count() == 1
    refreshed = db_session.query(ManagedSalesOrderItem).one()
    assert refreshed.quantity == 3
    assert refreshed.unit_gross_profit == Decimal("9.0000")
    assert refreshed.gross_profit == Decimal("27.0000")
    assert refreshed.gross_margin_rate == Decimal("75.0000")


def test_managed_orders_session_status_and_unknown_sku(client, db_session):
    session = client.post(
        "/api/managed-orders/session",
        json={
            "session_status": "needs_login",
            "source_url": "https://supply.aliexpress.com/",
            "message": "请重新登录",
        },
    )
    assert session.status_code == 200
    assert session.json()["session_status"] == "needs_login"

    response = client.post(
        "/api/managed-orders/sync",
        json=managed_order_payload(),
    )
    assert response.status_code == 200
    assert response.json()["unmatched_cost_count"] == 1
    item = db_session.query(ManagedSalesOrderItem).one()
    assert item.unit_cost is None
    assert item.gross_profit is None

    status = client.get("/api/managed-orders/status")
    assert status.status_code == 200
    assert status.json()["session_status"] == "valid"
    assert status.json()["summary"]["unmatched_cost_count"] == 1


def test_managed_orders_sync_rejects_non_gsp_source(client):
    payload = managed_order_payload()
    payload["source_url"] = "https://example.com/orders"
    response = client.post("/api/managed-orders/sync", json=payload)
    assert response.status_code == 422
