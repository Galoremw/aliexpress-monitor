from decimal import Decimal

from app.db.models import CommodityProduct, SalesOrder, SalesOrderItem


def managed_order_payload(*, quantity=2, supply_price=10):
    return {
        "source_url": "https://csp.aliexpress.com/m_apps/ascp/aechoice.purchase_jit_order_list",
        "orders": [{
            "order_number": "JIT-ORDER-1001",
            "order_type": "jit",
            "platform_created_at": "2026-12-30T09:30:00+08:00",
            "fulfillment_deadline_at": "2026-12-31T12:00:00+08:00",
            "fulfillment_status": "Ready to warehouse",
            "store_name": "Galore Store",
            "items": [{"merchant_sku": "sku-001", "item_title": "Demo product", "unit_supply_price": supply_price, "quantity": quantity}],
        }],
    }


def test_managed_orders_sync_is_idempotent_and_calculates_sku_margin(client, db_session):
    db_session.add(CommodityProduct(sku="SKU-001", name_zh="Demo SKU", cost_price=Decimal("3.0000")))
    db_session.commit()

    first = client.post("/api/managed-orders/sync", json=managed_order_payload())
    assert first.status_code == 200, first.text
    assert first.json()["created_count"] == 1
    assert first.json()["item_count"] == 1
    assert first.json()["unmatched_cost_count"] == 0

    order = db_session.query(SalesOrder).one()
    item = db_session.query(SalesOrderItem).one()
    assert order.order_type == "JIT"
    assert order.fulfillment_status == "Ready to warehouse"
    assert item.cost_price == Decimal("3.0000")
    assert item.estimated_gross_profit == Decimal("14.0000")
    assert item.supply_price_known is True

    second = client.post("/api/managed-orders/sync", json=managed_order_payload(quantity=3, supply_price=12))
    assert second.status_code == 200, second.text
    assert second.json()["created_count"] == 0
    assert second.json()["updated_count"] == 1
    assert db_session.query(SalesOrder).count() == 1
    assert db_session.query(SalesOrderItem).count() == 1
    refreshed = db_session.query(SalesOrderItem).one()
    assert refreshed.quantity == 3
    assert refreshed.estimated_gross_profit == Decimal("27.0000")
    assert refreshed.supply_price == Decimal("12.0000")


def test_managed_orders_missing_price_does_not_invent_profit(client, db_session):
    payload = managed_order_payload(supply_price=None)
    response = client.post("/api/managed-orders/sync", json=payload)
    assert response.status_code == 200, response.text
    assert response.json()["unpriced_item_count"] == 1
    item = db_session.query(SalesOrderItem).one()
    assert item.supply_price_known is False
    assert item.total_supply_amount == Decimal("0.0000")
    assert item.estimated_gross_profit == Decimal("0.0000")


def test_managed_orders_session_status_and_unknown_sku(client, db_session):
    session = client.post("/api/managed-orders/session", json={
        "session_status": "needs_login",
        "source_url": "https://csp.aliexpress.com/",
        "message": "Seller session expired",
    })
    assert session.status_code == 200
    assert session.json()["session_status"] == "needs_login"

    response = client.post("/api/managed-orders/sync", json=managed_order_payload())
    assert response.status_code == 200
    assert response.json()["unmatched_cost_count"] == 1
    item = db_session.query(SalesOrderItem).one()
    assert item.cost_price == Decimal("0.0000")
    status = client.get("/api/managed-orders/status")
    assert status.status_code == 200
    assert status.json()["session_status"] == "valid"
    assert status.json()["summary"]["unmatched_cost_count"] == 1


def test_managed_orders_sync_accepts_legacy_extension_fields(client, db_session):
    payload = managed_order_payload()
    payload["orders"][0]["source_payload"] = {"page_title": "JIT"}
    payload["orders"][0]["items"][0]["fulfillment_status"] = "Ready to warehouse"
    payload["orders"][0]["items"][0]["source_payload"] = {"order_number": "JIT-ORDER-1001"}
    response = client.post("/api/managed-orders/sync", json=payload)
    assert response.status_code == 200, response.text
    assert db_session.query(SalesOrderItem).count() == 1


def test_erp_orders_api_hides_unknown_supply_price(client, db_session):
    assert client.post("/api/managed-orders/sync", json=managed_order_payload(supply_price=None)).status_code == 200
    listed = client.get("/api/managed-orders")
    assert listed.status_code == 200
    line = listed.json()[0]["items"][0]
    assert line["unit_supply_price"] is None
    assert line["gross_profit"] is None


def test_managed_orders_sync_accepts_dchain_web_iframe_source(client, db_session):
    payload = managed_order_payload()
    payload["source_url"] = "https://dchain-web.aliexpress.com/pages/aechoice/purchase_jit_order_list?channelId=2439460"
    response = client.post("/api/managed-orders/sync", json=payload)
    assert response.status_code == 200, response.text
    assert response.json()["order_count"] == 1


def test_managed_orders_sync_rejects_non_seller_source(client):
    payload = managed_order_payload()
    payload["source_url"] = "https://example.com/orders"
    response = client.post("/api/managed-orders/sync", json=payload)
    assert response.status_code == 422
