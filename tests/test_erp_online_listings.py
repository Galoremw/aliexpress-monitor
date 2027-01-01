from app.db.models import OnlineListing
from app.services.online_listings_seed import ONLINE_LISTING_STORES, ensure_online_listing_seed


def test_online_listings_page_replaces_mock_rows_with_real_export(client, db_session) -> None:
    db_session.add(
        OnlineListing(
            product_id="FAKE-SMT-3D-001",
            store_name="Mock Store",
            title="Mock online listing",
            category_name="Mock category",
            fulfillment_type="FULL_MANAGED",
            status="SELLING",
            variants_json=[{"sku": "SMT-3D-001", "price": 999, "stock": 999}],
        )
    )
    db_session.commit()

    response = client.get("/online-listings")

    assert response.status_code == 200
    assert "online-listing-summary" in response.text
    assert "Galore 3D Home Store" in response.text
    assert db_session.query(OnlineListing).count() == 846
    assert db_session.query(OnlineListing).filter_by(product_id="FAKE-SMT-3D-001").count() == 0
    assert len(ONLINE_LISTING_STORES) == 5

    listings = client.get("/api/erp/online-listings?page_size=100")
    assert listings.status_code == 200
    payload = listings.json()
    assert payload["total"] == 846
    assert payload["status_counts"] == {
        "SELLING": 846,
        "PENDING": 0,
        "AUDITING": 0,
        "REJECTED": 0,
        "DELISTED": 0,
    }
    assert payload["summary"] == {
        "selling_listings": 846,
        "variant_count": 2658,
        "stock_total": 16925,
    }
    assert set(payload["stores"]) == set(ONLINE_LISTING_STORES)
    assert len(payload["items"]) == 100


def test_online_listings_api_filters_real_store_category_sku_and_pages(client) -> None:
    client.get("/online-listings")

    by_sku = client.get(
        "/api/erp/online-listings",
        params={"keyword": "3DPPRZ-01-1pc-b", "status": "SELLING"},
    )
    assert by_sku.status_code == 200
    assert by_sku.json()["total"] == 1
    assert by_sku.json()["items"][0]["product_id"] == "1005013898359125"
    variant = by_sku.json()["items"][0]["variants"][0]
    assert variant["sku"] == "3DPPRZ-01-1pc-b"
    assert variant["price"] == 20.0
    assert variant["stock"] == 5

    category = by_sku.json()["items"][0]["category_name"]
    filtered = client.get(
        "/api/erp/online-listings",
        params={
            "store": "0413Rookie Exquisite Store",
            "category": category,
            "fulfillment_type": "FULL_MANAGED",
            "status": "SELLING",
            "page_size": 100,
        },
    )
    assert filtered.status_code == 200
    assert filtered.json()["total"] > 1
    assert all(
        item["store_name"] == "0413Rookie Exquisite Store"
        and item["category_name"] == category
        and item["fulfillment_type"] == "FULL_MANAGED"
        and item["status"] == "SELLING"
        for item in filtered.json()["items"]
    )

    first_page = client.get("/api/erp/online-listings?page=1&page_size=100")
    second_page = client.get("/api/erp/online-listings?page=2&page_size=100")
    assert second_page.status_code == 200
    assert second_page.json()["total"] == 846
    assert len(second_page.json()["items"]) == 100
    assert first_page.json()["items"][-1]["id"] != second_page.json()["items"][0]["id"]


def test_online_listings_sync_is_idempotent(db_session) -> None:
    assert ensure_online_listing_seed(db_session) == 846
    assert ensure_online_listing_seed(db_session) == 0
    assert db_session.query(OnlineListing).count() == 846
