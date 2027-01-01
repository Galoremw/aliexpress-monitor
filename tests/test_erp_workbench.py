from app.db.models import ErpStock, Product, Store


def make_product(db_session, suffix: str = "1") -> Product:
    store = Store(name=f"ERP Store {suffix}", url=f"https://www.aliexpress.com/store/erp-{suffix}")
    db_session.add(store)
    db_session.flush()
    product = Product(
        store_id=store.id,
        aliexpress_product_id=f"100500ERP{suffix}",
        url=f"https://www.aliexpress.com/item/100500ERP{suffix}.html",
        title="Original monitored title",
    )
    db_session.add(product)
    db_session.commit()
    db_session.refresh(product)
    return product


def test_listing_update_saves_local_draft_without_overwriting_source_product(client, db_session):
    product = make_product(db_session)
    response = client.post(
        f"/api/erp/products/{product.id}/update",
        json={
            "optimized_title": "Optimized local listing title",
            "selling_points": "Lightweight\nEasy setup",
            "description": "Locally reviewed description",
            "faq": "Q: Is it reusable?\nA: Yes.",
            "material": "PETG",
            "filament_grams": 23.5,
            "length_mm": 80,
            "width_mm": 45,
            "height_mm": 30,
            "purchase_cost": 4.2,
            "carton_name": "10 号半",
            "shipment_weight_g": 78.5,
        },
    )

    assert response.status_code == 200, response.text
    data = response.json()
    assert data["status"] == "DRAFT"
    assert data["optimized_title"] == "Optimized local listing title"
    assert data["material"] == "PETG"
    assert data["filament_grams"] == 23.5
    assert db_session.get(Product, product.id).title == "Original monitored title"


def test_listing_update_accepts_form_data_and_rejects_invalid_material(client, db_session):
    product = make_product(db_session, "form")
    response = client.post(
        f"/api/erp/products/{product.id}/update",
        data={"optimized_title": "A title saved from a regular form", "material": "PLA"},
    )
    assert response.status_code == 200, response.text
    assert response.json()["optimized_title"] == "A title saved from a regular form"

    invalid = client.post(
        f"/api/erp/products/{product.id}/update",
        json={"material": "ABS"},
    )
    assert invalid.status_code == 422


def test_quick_adjust_updates_stock_and_creates_ledger_transaction(client, db_session):
    product = make_product(db_session, "count")
    stock = ErpStock(
        product_id=product.id,
        sku="ERP-COUNT-01",
        on_hand=12,
        reserved=3,
        incoming=8,
        reorder_threshold=4,
        location="A-01-01",
    )
    db_session.add(stock)
    db_session.commit()
    db_session.refresh(stock)

    response = client.post(
        f"/api/erp/stocks/{stock.id}/quick-adjust",
        json={"new_quantity": 7, "remarks": "清点差异"},
    )
    assert response.status_code == 200, response.text
    assert response.json()["on_hand"] == 7
    assert response.json()["available"] == 4
    ledger = client.get(f"/api/erp/stocks/{stock.id}/transactions")
    assert ledger.status_code == 200
    transaction = ledger.json()["transactions"][0]
    assert transaction["quantity_change"] == -5
    assert transaction["quantity_before"] == 12
    assert transaction["quantity_after"] == 7
    assert transaction["remarks"] == "清点差异"


def test_location_update_and_new_workbench_pages(client, db_session):
    product = make_product(db_session, "location")
    stock = ErpStock(product_id=product.id, sku="ERP-LOC-01", on_hand=4)
    db_session.add(stock)
    db_session.commit()
    db_session.refresh(stock)

    location = client.post(
        f"/api/erp/stocks/{stock.id}/location", json={"location": "B-02-04"}
    )
    assert location.status_code == 200, location.text
    assert location.json()["location"] == "B-02-04"
    assert "编辑 / AI优化" in client.get("/commodity-products").text
    assert "10 号半" in client.get(f"/commodity-products/{product.id}/edit").text
    assert "仓库清单" in client.get("/inventory").text
