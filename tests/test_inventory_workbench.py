from decimal import Decimal

from sqlalchemy import func, select

from app.db.models import CommodityProduct, InventoryStock, OnlineListing, Warehouse
from app.services.inventory import (
    apply_active_inventory_reconciliation,
    plan_active_inventory_reconciliation,
)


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


def test_reconcile_deletes_zero_and_non_selling_stock_enriches_active_profile_and_is_idempotent(
    db_session,
):
    warehouse = Warehouse(code="WH_TX", name="塘厦仓", is_default=True)
    db_session.add(warehouse)
    db_session.flush()

    active = CommodityProduct(
        sku="ACTIVE-MISSING",
        name_zh="ACTIVE-MISSING",
        cost_price=Decimal("0"),
        gallery_json=[],
    )
    zero = CommodityProduct(sku="ZERO", name_zh="零库存商品", cost_price=Decimal("1.0"))
    delisted = CommodityProduct(sku="DELISTED", name_zh="已下架商品", cost_price=Decimal("2.0"))
    db_session.add_all([active, zero, delisted])
    db_session.flush()

    listing_active = OnlineListing(
        product_id="listing-active",
        store_name="Store",
        title="中文在售商品",
        status="SELLING",
        image_url="https://img.example/ACTIVE-MISSING.jpg",
        variants_json=[{"sku_code": "ACTIVE-MISSING", "supply_price": 2.0}],
    )
    listing_delisted = OnlineListing(
        product_id="listing-delisted",
        store_name="Store",
        title="已下架",
        status="DELISTED",
        variants_json=[{"sku_code": "DELISTED", "supply_price": 3.0}],
    )
    db_session.add_all([listing_active, listing_delisted])
    db_session.flush()

    db_session.add_all([
        InventoryStock(
            warehouse_id=warehouse.id,
            product_id=active.id,
            total_quantity=8,
            reserved_quantity=2,
            available_quantity=6,
        ),
        InventoryStock(
            warehouse_id=warehouse.id,
            product_id=zero.id,
            total_quantity=0,
            available_quantity=0,
        ),
        InventoryStock(
            warehouse_id=warehouse.id,
            product_id=delisted.id,
            total_quantity=3,
            available_quantity=3,
        ),
    ])
    db_session.flush()

    plan = plan_active_inventory_reconciliation(db_session, warehouse_id=warehouse.id)
    assert plan.summary() == {
        "selling_variant_sku_count": 1,
        "retained_sku_count": 1,
        "retained_stock_row_count": 1,
        "zero_stock_rows_to_delete": 1,
        "non_selling_rows_to_delete": 1,
        "stock_rows_to_delete": 2,
        "product_profiles_to_update": 1,
        "incomplete_profile_skus": [],
        "total_quantity": 8,
        "available_quantity": 6,
        "reserved_quantity": 2,
        "in_transit_quantity": 0,
    }

    apply_active_inventory_reconciliation(db_session, plan)
    db_session.flush()
    db_session.refresh(active)
    assert db_session.scalar(select(func.count()).select_from(InventoryStock)) == 1
    assert active.name_zh == "中文在售商品"
    assert active.cost_price == Decimal("2.0")
    assert active.gallery_json == ["https://img.example/ACTIVE-MISSING.jpg"]

    repeated = plan_active_inventory_reconciliation(db_session, warehouse_id=warehouse.id)
    assert repeated.stock_ids_to_delete == []
    assert repeated.profile_updates == []

