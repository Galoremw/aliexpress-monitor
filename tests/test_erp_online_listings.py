from app.db.models import OnlineListing


def test_online_listings_page_seeds_screenshot_distribution(client, db_session) -> None:
    response = client.get("/online-listings")

    assert response.status_code == 200
    assert "在线产品" in response.text
    assert "Galore 3D Home Store" in response.text
    assert db_session.query(OnlineListing).count() == 393

    listings = client.get("/api/erp/online-listings?page_size=1")
    assert listings.status_code == 200
    assert listings.json()["status_counts"] == {
        "SELLING": 162,
        "PENDING": 0,
        "AUDITING": 0,
        "REJECTED": 17,
        "DELISTED": 214,
    }


def test_online_listings_api_filters_store_status_keyword_and_fulfillment(client) -> None:
    client.get("/online-listings")

    by_sku = client.get(
        "/api/erp/online-listings",
        params={"keyword": "QXKZ_001_Black", "status": "SELLING"},
    )
    assert by_sku.status_code == 200
    assert by_sku.json()["total"] == 1
    assert by_sku.json()["items"][0]["product_id"] == "1005013916936368"

    filtered = client.get(
        "/api/erp/online-listings",
        params={
            "store": "XiHoGalore 3D Home Store",
            "fulfillment_type": "海外备货",
            "status": "SELLING",
            "page_size": 100,
        },
    )
    assert filtered.status_code == 200
    assert filtered.json()["total"] > 0
    assert all(
        item["store_name"] == "XiHoGalore 3D Home Store"
        and item["fulfillment_type"] == "海外备货"
        and item["status"] == "SELLING"
        for item in filtered.json()["items"]
    )

