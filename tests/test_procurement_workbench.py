from decimal import Decimal

from app.db.models import CommodityProduct, PurchasingOrder, PurchasingOrderItem, Warehouse


def test_procurement_workbench_still_lists_ordered_products(client, db_session):
    warehouse = Warehouse(code="WH_PO", name="Procurement warehouse", is_default=True)
    product = CommodityProduct(
        sku="PO-WORKBENCH-01",
        name_zh="Procurement product",
        cost_price=Decimal("2.00"),
        gallery_json=[],
    )
    db_session.add_all([warehouse, product])
    db_session.flush()
    order = PurchasingOrder(
        po_number="PO-WORKBENCH-01",
        supplier_name="Supplier",
        target_warehouse_id=warehouse.id,
        status="pending_arrival",
        items=[
            PurchasingOrderItem(
                product_id=product.id,
                quantity_ordered=2,
                unit_price=Decimal("2.00"),
            )
        ],
    )
    db_session.add(order)
    db_session.commit()

    response = client.get("/api/erp/procurement/orders")

    assert response.status_code == 200
    assert response.json()[0]["items"][0]["sku"] == "PO-WORKBENCH-01"
