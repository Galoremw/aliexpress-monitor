from decimal import Decimal

from app.db.models import (
    CommodityProduct,
    InventoryStock,
    PurchasingOrder,
    PurchasingOrderItem,
    Warehouse,
)


def _seed_erp(db_session):
    warehouse = Warehouse(code="WH_TX", name="塘厦仓", is_default=True)
    product = CommodityProduct(
        sku="3DESP32-001",
        name_zh="ESP32 外壳",
        name_en="ESP32 Case",
        product_type="SINGLE",
        cost_price=Decimal("2.5000"),
        length_mm=Decimal("32.00"),
        width_mm=Decimal("18.00"),
        height_mm=Decimal("16.00"),
        net_weight_g=Decimal("7.250"),
        filament_type="PLA",
        sliced_weight_g=Decimal("9.500"),
        print_duration_minutes=Decimal("44.00"),
        carton_model="10号半",
        nas_directory_unc=r"\\nas\products\3DESP32-001",
    )
    db_session.add_all([warehouse, product])
    db_session.flush()
    stock = InventoryStock(
        warehouse_id=warehouse.id,
        product_id=product.id,
        total_quantity=3,
        reserved_quantity=0,
        available_quantity=3,
        in_transit_quantity=4,
        safety_stock_min=3,
    )
    order = PurchasingOrder(
        po_number="PO-2026-001",
        supplier_name="深圳供应商",
        target_warehouse_id=warehouse.id,
        status="pending_arrival",
        total_amount=Decimal("10.00"),
        shipping_fee=Decimal("1.00"),
        external_order_id="1688-998877",
        tracking_number="SF123456",
        items=[
            PurchasingOrderItem(
                product_id=product.id,
                supplier_sku_title="PLA 外壳黑色",
                quantity_ordered=4,
                unit_price=Decimal("2.5000"),
            )
        ],
    )
    db_session.add_all([stock, order])
    db_session.flush()
    return warehouse, product, stock, order


def test_erp_product_search_includes_3d_specs_and_nas_marker(client, db_session):
    _, product, _, _ = _seed_erp(db_session)

    response = client.get("/api/erp/products?keyword=ESP32")

    assert response.status_code == 200
    assert len(response.json()) == 1
    row = response.json()[0]
    assert row["id"] == product.id
    assert row["sku"] == "3DESP32-001"
    assert row["filament_type"] == "PLA"
    assert Decimal(row["sliced_weight_g"]) == Decimal("9.500")
    assert row["carton_model"] == "10号半"
    assert row["nas_archived"] is True
    assert row["nas_directory_unc"].endswith("3DESP32-001")

    case_insensitive_exact = client.get(
        "/api/erp/products", params={"sku": "3desp32-001"}
    )
    assert case_insensitive_exact.status_code == 200
    assert [item["sku"] for item in case_insensitive_exact.json()] == ["3DESP32-001"]


def test_erp_stock_filters_summary_and_transaction_ledger(client, db_session):
    warehouse, _, _, _ = _seed_erp(db_session)

    stock_response = client.get("/api/erp/stocks?low_stock_only=true")
    summary_response = client.get("/api/erp/stocks/summary")
    transaction_response = client.get("/api/erp/transactions")

    assert stock_response.status_code == 200
    assert len(stock_response.json()) == 1
    stock = stock_response.json()[0]
    assert stock["warehouse_id"] == warehouse.id
    assert stock["total_quantity"] == 3
    assert stock["available_quantity"] == 3
    assert stock["reserved_quantity"] == 0
    assert stock["in_transit_quantity"] == 4
    assert stock["below_safety_stock"] is True
    assert summary_response.json() == {
        "warehouse_id": warehouse.id,
        "total_quantity": 3,
        "available_quantity": 3,
        "reserved_quantity": 0,
        "in_transit_quantity": 4,
        "total_value": "7.5000",
        "currency": "CNY",
    }
    assert transaction_response.status_code == 200
    assert transaction_response.json() == []


def test_procurement_list_and_receive_updates_transit_stock_and_ledger(client, db_session):
    _, product, _, order = _seed_erp(db_session)

    listing = client.get("/api/erp/procurement/orders")
    assert listing.status_code == 200
    listed_order = listing.json()[0]
    assert listed_order["id"] == order.id
    assert listed_order["status"] == "pending_arrival"
    assert listed_order["order_1688_no"] == "1688-998877"
    assert listed_order["tracking_number"] == "SF123456"
    assert Decimal(listed_order["procurement_total"]) == Decimal("11.00")
    assert listed_order["items"][0]["sku"] == product.sku
    assert listed_order["items"][0]["quantity_ordered"] == 4

    received = client.post(f"/api/erp/procurement/orders/{order.id}/receive")
    assert received.status_code == 200
    assert received.json()["order"]["status"] == "completed"

    stock = client.get("/api/erp/stocks").json()[0]
    summary = client.get("/api/erp/stocks/summary").json()
    transactions = client.get("/api/erp/transactions").json()
    assert (stock["total_quantity"], stock["available_quantity"], stock["in_transit_quantity"]) == (
        7,
        7,
        0,
    )
    assert summary["total_quantity"] == 7
    assert summary["available_quantity"] == 7
    assert summary["in_transit_quantity"] == 0
    assert len(transactions) == 1
    assert transactions[0]["transaction_type"] == "采购入库"
    assert transactions[0]["quantity_change"] == 4

    repeated_receive = client.post(f"/api/erp/procurement/orders/{order.id}/receive")
    assert repeated_receive.status_code == 200
    assert client.get("/api/erp/transactions").json() == transactions


def test_receive_rejects_missing_and_unpaid_orders(client, db_session):
    warehouse, product, _, _ = _seed_erp(db_session)
    draft = PurchasingOrder(
        po_number="PO-DRAFT",
        supplier_name="Supplier",
        target_warehouse_id=warehouse.id,
        status="draft",
        items=[
            PurchasingOrderItem(
                product_id=product.id,
                quantity_ordered=1,
                unit_price=Decimal("1.00"),
            )
        ],
    )
    db_session.add(draft)
    db_session.flush()
    db_session.commit()

    assert client.post(f"/api/erp/procurement/orders/{draft.id}/receive").status_code == 409
    assert client.post("/api/erp/procurement/orders/9999/receive").status_code == 404


def test_inventory_workbench_reads_canonical_stock_with_filters_and_summary(client, db_session):
    warehouse, product, stock, _ = _seed_erp(db_session)

    response = client.get(
        "/api/erp/inventory/workbench",
        params={"warehouse_id": warehouse.id, "zone": "all", "keyword": "3DESP32", "page_size": 100},
    )

    assert response.status_code == 200, response.text
    payload = response.json()
    assert payload["selected_warehouse_id"] == warehouse.id
    assert payload["total"] == 1
    assert payload["summary"] == {
        "stock_count": 1,
        "total_quantity": 3,
        "available_quantity": 3,
        "total_value": "7.5000",
    }
    assert payload["zone_counts"] == {"picking": 1, "defective": 0, "all": 1}
    assert payload["items"][0]["id"] == stock.id
    assert payload["items"][0]["product_id"] == product.id
    assert payload["items"][0]["sku"] == product.sku
    assert payload["items"][0]["total"] == 3
    assert payload["items"][0]["sales"] == {"3": 0, "7": 0, "15": 0, "30": 0}

    exact_miss = client.get(
        "/api/erp/inventory/workbench",
        params={"warehouse_id": warehouse.id, "zone": "all", "keyword": "3DESP", "match_mode": "exact"},
    )
    assert exact_miss.status_code == 200
    assert exact_miss.json()["total"] == 0
    exact_case_insensitive = client.get(
        "/api/erp/inventory/workbench",
        params={
            "warehouse_id": warehouse.id,
            "zone": "all",
            "search_field": "sku",
            "keyword": "3desp32-001",
            "match_mode": "exact",
        },
    )
    assert exact_case_insensitive.status_code == 200
    assert exact_case_insensitive.json()["total"] == 1
    assert exact_case_insensitive.json()["items"][0]["sku"] == "3DESP32-001"
    inventory_floor = client.get(
        "/api/erp/inventory/workbench",
        params={"warehouse_id": warehouse.id, "zone": "all", "min_available": 4},
    )
    assert inventory_floor.status_code == 200
    assert inventory_floor.json()["total"] == 0


def test_inventory_actions_adjust_stock_set_location_and_search_note(client, db_session):
    warehouse, product, stock, _ = _seed_erp(db_session)

    adjusted = client.post(
        f"/api/erp/inventory/stocks/{stock.id}/adjust",
        json={"new_quantity": 5, "remarks": "盘点差异"},
    )
    assert adjusted.status_code == 200, adjusted.text
    assert adjusted.json()["total_quantity"] == 5
    assert adjusted.json()["available_quantity"] == 5

    location = client.post(
        f"/api/erp/inventory/stocks/{stock.id}/location", json={"location": "A-01-03"}
    )
    assert location.status_code == 200, location.text
    assert location.json()["location"] == "A-01-03"

    note = client.post(
        f"/api/erp/inventory/stocks/{stock.id}/note", json={"remarks": "check shelf label"}
    )
    assert note.status_code == 200, note.text
    matching = client.get(
        "/api/erp/inventory/workbench",
        params={"warehouse_id": warehouse.id, "zone": "all", "search_field": "remarks", "keyword": "shelf label"},
    )
    assert matching.status_code == 200, matching.text
    assert [item["id"] for item in matching.json()["items"]] == [stock.id]


def test_inventory_page_renders_warehouse_workbench(client, db_session):
    warehouse, _, _, _ = _seed_erp(db_session)

    response = client.get("/inventory")

    assert response.status_code == 200, response.text
    assert "仓库清单" in response.text
    assert f"{warehouse.name} ({warehouse.code})" in response.text
    assert 'data-api="/api/erp/inventory/workbench"' in response.text
