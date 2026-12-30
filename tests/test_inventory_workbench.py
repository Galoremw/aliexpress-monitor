from decimal import Decimal

from app.db.models import CommodityProduct, InventoryStock, Warehouse


def test_inventory_workbench_product_rows_include_gallery_image_url(client, db_session):
    warehouse = Warehouse(code="WH_IMG", name="Image warehouse", is_default=True)
    product = CommodityProduct(
        sku="IMG-WORKBENCH-01",
        name_zh="Product with a gallery image",
        cost_price=Decimal("1.00"),
        gallery_json=["https://images.example/product.png"],
    )
    db_session.add_all([warehouse, product])
    db_session.flush()
    db_session.add(
        InventoryStock(
            warehouse_id=warehouse.id,
            product_id=product.id,
            total_quantity=1,
            available_quantity=1,
        )
    )
    db_session.commit()

    response = client.get("/api/erp/products?sku=IMG-WORKBENCH-01")

    assert response.status_code == 200
    assert response.json()[0]["image_url"] == "https://images.example/product.png"
