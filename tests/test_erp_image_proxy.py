import json

from app.api.erp import product_image_url
from app.db.models import CommodityProduct, OnlineListing
from app.services.online_listing_sync import sync_real_online_listings


def test_nas_thumbnail_rejects_non_image_and_path_traversal(client, tmp_path):
    non_image = client.get(
        "/api/erp/images/nas-thumbnail", params={"path": str(tmp_path / "notes.txt")}
    )
    traversal = client.get(
        "/api/erp/images/nas-thumbnail", params={"path": r"C:\nas\..\private.png"}
    )

    assert non_image.status_code == 400
    assert traversal.status_code == 400


def test_nas_thumbnail_returns_404_for_missing_image(client, tmp_path):
    response = client.get(
        "/api/erp/images/nas-thumbnail", params={"path": str(tmp_path / "missing.webp")}
    )

    assert response.status_code == 404


def test_nas_thumbnail_serves_existing_image(client, tmp_path):
    image_path = tmp_path / "mock.jpg"
    image_path.write_bytes(b"mock image bytes")

    response = client.get("/api/erp/images/nas-thumbnail", params={"path": str(image_path)})

    assert response.status_code == 200
    assert response.headers["content-type"] == "image/jpeg"
    assert response.content == b"mock image bytes"


def test_product_image_resolution_handles_http_unc_and_empty_gallery():
    assert product_image_url(["https://ae-pic.example/item.jpg"]) == "https://ae-pic.example/item.jpg"

    unc_url = product_image_url([r"\\192.168.66.115\团队文件-Codex电商运营专用\sku\main.png"])
    assert unc_url is not None
    assert unc_url.startswith("/api/erp/images/nas-thumbnail?path=")
    assert "%5C%5C192.168.66.115" in unc_url
    assert product_image_url([]) is None
    assert product_image_url(None) is None


def test_listing_sync_saves_listing_image_and_matches_variant_sku(db_session, tmp_path):
    commodity = CommodityProduct(
        sku="SKU-IMAGE-001",
        name_zh="测试商品",
        gallery_json=["not an image"],
    )
    db_session.add(commodity)
    db_session.commit()

    image_url = "https://ae-pic-a1.aliexpress-media.com/kf/product-real.jpg"
    source_path = tmp_path / "real_listings.json"
    source_path.write_text(
        json.dumps(
            [
                {
                    "productId": "1005001234567890",
                    "storeName": "Choice Store",
                    "title": "Real product listing",
                    "imageUrl": image_url,
                    "status": "SELLING",
                    "variants": [{"sku": "SKU-IMAGE-001", "stock": 12}],
                }
            ]
        ),
        encoding="utf-8",
    )
    result = sync_real_online_listings(db_session, source_path=source_path)

    listing = db_session.query(OnlineListing).one()
    db_session.refresh(commodity)
    assert listing.image_url == image_url
    assert listing.variants_json[0]["sku_code"] == "SKU-IMAGE-001"
    assert commodity.gallery_json == [image_url]
    assert result["listings_created"] == 1
    assert result["commodity_products_updated"] == 1
