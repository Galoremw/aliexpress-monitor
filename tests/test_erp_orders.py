from datetime import datetime, timezone
from decimal import Decimal

from sqlalchemy import inspect

from app.db.base import Base
from app.db.models import CommodityProduct, SalesOrder, SalesOrderItem
from app.services.sales_orders import (
    list_sales_orders,
    sales_orders_summary,
    sync_or_create_sales_order,
)


def make_commodity(db_session, sku="SKU-ORDER-1", cost="4.2500"):
    product = CommodityProduct(sku=sku, name_zh=f"商品 {sku}", cost_price=Decimal(cost))
    db_session.add(product)
    db_session.commit()
    return product


def make_order(db_session, order_no, *, store="示例店铺", status="PENDING_SHIP", sku="SKU-ORDER-1", quantity=2, supply="10.0000", order_type="JIT"):
    return sync_or_create_sales_order(
        db_session,
        {
            "order_no": order_no,
            "store_name": store,
            "status": status,
            "order_type": order_type,
            "items": [
                {
                    "sku": sku,
                    "quantity": quantity,
                    "supply_price": supply,
                    "product_title": f"{sku} 商品标题",
                }
            ],
        },
    )


def test_sales_order_models_create_all_and_have_relationships(db_session):
    assert "sales_orders" in Base.metadata.tables
    assert "sales_order_items" in Base.metadata.tables
    assert inspect(db_session.bind).has_table("sales_orders")
    assert inspect(db_session.bind).has_table("sales_order_items")
    assert SalesOrder.items.property.back_populates == "order"
    assert SalesOrderItem.order.property.back_populates == "items"
    assert any(index.unique for index in SalesOrder.__table__.indexes if "order_no" in index.name)


def test_model_flush_uses_related_commodity_cost_when_cost_is_omitted(db_session):
    product = make_commodity(db_session, sku="SKU-MODEL-COST", cost="2.7500")
    order = SalesOrder(order_no="JIT-MODEL-01", items=[])
    order.items.append(
        SalesOrderItem(
            product_id=product.id,
            sku=product.sku,
            quantity=4,
            supply_price=Decimal("5.0000"),
        )
    )
    db_session.add(order)
    db_session.commit()

    assert order.items[0].cost_price == Decimal("2.7500")
    assert order.items[0].estimated_gross_profit == Decimal("9.0000")


def test_sync_matches_sku_and_calculates_item_profit(db_session):
    product = make_commodity(db_session)

    order = sync_or_create_sales_order(
        db_session,
        order_no="JIT-1001",
        store_name="North Shop",
        items=[
            {
                "sku": " sku-order-1 ",
                "quantity": 2,
                "supply_price": "10.5555",
                "product_title": "托管订单商品",
            }
        ],
    )
    db_session.commit()
    db_session.refresh(order)
    item = order.items[0]

    assert order.order_type == "JIT"
    assert item.product_id == product.id
    assert item.cost_price == Decimal("4.2500")
    assert item.total_supply_amount == Decimal("21.1110")
    assert item.total_cost_amount == Decimal("8.5000")
    assert item.estimated_gross_profit == Decimal("12.6110")


def test_summary_totals_and_margin_across_orders(db_session):
    make_commodity(db_session)
    make_order(db_session, "JIT-2001", quantity=2, supply="10.0000")
    make_order(
        db_session,
        "JIT-2002",
        store="另一店铺",
        status="SHIPPED",
        quantity=3,
        supply="8.0000",
    )
    db_session.commit()

    summary = sales_orders_summary(db_session)
    assert summary["total_orders"] == 2
    assert summary["pending_ship_orders"] == 1
    assert summary["pending_jit_orders"] == 1
    assert summary["total_quantity"] == 5
    assert summary["total_supply_amount"] == Decimal("44.0000")
    assert summary["total_cost_amount"] == Decimal("21.2500")
    assert summary["estimated_gross_profit"] == Decimal("22.7500")
    assert summary["average_gross_margin_rate"] == Decimal("51.70")


def test_list_orders_filters_keyword_store_status_and_paginates(db_session):
    make_commodity(db_session)
    make_commodity(db_session, sku="SKU-ORDER-2", cost="1.0000")
    make_order(db_session, "JIT-3001", store="North Shop", sku="SKU-ORDER-1")
    make_order(
        db_session,
        "JIT-3002",
        store="South Shop",
        sku="SKU-ORDER-2",
        status="SHIPPED",
    )
    make_order(db_session, "JIT-3003", store="North Shop", sku="SKU-ORDER-2")
    db_session.commit()

    page, total = list_sales_orders(db_session, store_name="North Shop", page=1, page_size=1)
    assert total == 2
    assert len(page) == 1
    assert page[0].store_name == "North Shop"

    matched, matched_total = list_sales_orders(
        db_session, keyword="SKU-ORDER-2", status="SHIPPED", page=1, page_size=10
    )
    assert matched_total == 1
    assert matched[0].order_no == "JIT-3002"

    by_order_no, order_total = list_sales_orders(db_session, keyword="3003")
    assert order_total == 1
    assert by_order_no[0].order_no == "JIT-3003"

    for order in db_session.query(SalesOrder).all():
        order.created_at = datetime(2026, 12, 30, tzinfo=timezone.utc)
    db_session.commit()
    date_matched, date_total = list_sales_orders(
        db_session, date_from="2026-12-30", date_to="2026-12-30"
    )
    assert date_total == 3
    assert len(date_matched) == 3


def test_sync_without_items_keeps_existing_order_lines(db_session):
    make_commodity(db_session)
    order = make_order(db_session, "JIT-KEEP-LINES")
    sync_or_create_sales_order(
        db_session, {"order_no": order.order_no, "status": "SHIPPED"}
    )
    db_session.commit()

    assert order.status == "SHIPPED"
    assert len(order.items) == 1


def test_workbench_summary_and_finance_csv_export(client, db_session):
    make_commodity(db_session)
    make_order(db_session, "JIT-CSV-01", quantity=2, supply="12.5000")
    db_session.commit()

    workbench = client.get("/api/erp/orders/workbench?store_name=%E7%A4%BA%E4%BE%8B%E5%BA%97%E9%93%BA")
    assert workbench.status_code == 200, workbench.text
    assert workbench.json()["total"] == 1
    assert workbench.json()["items"][0]["items"][0]["estimated_gross_profit"] == "16.5000"
    assert workbench.json()["summary"]["total_orders"] == 1

    summary = client.get("/api/erp/orders/summary")
    assert summary.status_code == 200, summary.text
    assert summary.json()["estimated_gross_profit"] == "16.5000"

    exported = client.get("/api/erp/orders/export?status=PENDING_SHIP")
    assert exported.status_code == 200, exported.text
    assert "text/csv" in exported.headers["content-type"]
    text = exported.content.decode("utf-8-sig")
    assert "订单号,店铺,SKU,商品名,件数,供货价,成本价,总供货额,总成本,毛利,状态" in text
    assert "JIT-CSV-01,示例店铺,SKU-ORDER-1,SKU-ORDER-1 商品标题,2,12.5000,4.2500,25.0000,8.5000,16.5000,PENDING_SHIP" in text


def test_orders_page_is_registered(client):
    response = client.get("/orders")
    assert response.status_code == 200, response.text
    assert "全托管订单" in response.text
    assert "/static/orders.js" in response.text
