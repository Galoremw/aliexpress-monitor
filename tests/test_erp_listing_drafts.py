from app.api.erp import calculate_logistics, calculate_suggested_price
from app.db.models import ProductListingDraft


def test_suggested_price_uses_approved_formula() -> None:
    assert calculate_suggested_price(2) == 7.14
    assert calculate_suggested_price(0) == 2.94


def test_logistics_matches_10_half_carton_and_adds_box_buffer() -> None:
    estimate = calculate_logistics(
        {
            "product_type": "printed_3d",
            "length_cm": 17,
            "width_cm": 9,
            "height_cm": 5.4,
            "total_weight_kg": 0.2,
            "material": "PLA",
            "sliced_weight_g": 180,
        }
    )
    assert estimate["carton"]["name"] == "10号半纸箱"
    assert estimate["box_weight_g"] == 50
    assert estimate["buffer_weight_g"] == 5
    assert estimate["predicted_gross_weight_g"] == 255


def test_listing_draft_create_persists_matrix_attributes_and_media(client) -> None:
    response = client.post(
        "/api/erp/listing-drafts",
        json={
            "platform": "managed",
            "store_name": "塘厦全托管店",
            "title": "产品" * 58,
            "category_path": "家居与厨房用品 > 收纳",
            "attributes": {"品牌": "无品牌", "材质": "PLA"},
            "variants": [
                {
                    "variant_name": "红色 大号",
                    "sku_code": "BOX-R-L",
                    "supply_cost": 2,
                    "stock": 12,
                    "image_url": "https://example.test/red.jpg",
                },
                {
                    "variant_name": "蓝色 小号",
                    "sku_code": "BOX-B-S",
                    "supply_cost": 3,
                    "suggested_price": 12.5,
                    "price_manual": True,
                    "stock": 7,
                },
            ],
            "images": [
                {
                    "url": "https://example.test/main.jpg",
                    "role": "main_white",
                    "order": 0,
                },
                {
                    "url": "https://example.test/red.jpg",
                    "role": "gallery",
                    "order": 1,
                    "variant_sku": "BOX-R-L",
                },
            ],
            "packaging": {
                "product_type": "printed_3d",
                "length_cm": 17,
                "width_cm": 9,
                "height_cm": 5.4,
                "total_weight_kg": 0.2,
                "material": "PLA",
                "sliced_weight_g": 180,
            },
            "selling_points": ["轻巧耐用", "适合桌面收纳"],
            "desktop_description": "电脑端描述",
            "mobile_description": "[TBC] 手机端描述待补充",
        },
    )

    assert response.status_code == 201
    created = response.json()
    assert created["platform"] == "managed"
    assert created["title_review"]["valid"] is True
    assert created["tbc_warning"] is True
    assert created["variants"][0]["suggested_price"] == 7.14
    assert created["variants"][1]["suggested_price"] == 12.5
    assert created["attributes"] == {"品牌": "无品牌", "材质": "PLA"}
    assert created["images"][1]["variant_sku"] == "BOX-R-L"
    assert created["logistics"]["carton"]["name"] == "10号半纸箱"

    reloaded = client.get(f"/api/erp/listing-drafts/{created['id']}")
    assert reloaded.status_code == 200
    assert reloaded.json()["variants"] == created["variants"]
    assert reloaded.json()["attributes"] == created["attributes"]


def test_listing_draft_update_replaces_json_fields_and_list_endpoint(client) -> None:
    created = client.post(
        "/api/erp/listing-drafts",
        json={"title": "原始商品", "attributes": {"材质": "ABS"}},
    ).json()
    updated = client.put(
        f"/api/erp/listing-drafts/{created['id']}",
        json={
            "title": "更新后的商品",
            "attributes": {"材质": "PETG", "风格": "简约"},
            "variants": [{"variant_name": "标准款", "sku_code": "NEW-01", "supply_cost": 1.5}],
        },
    )

    assert updated.status_code == 200
    assert updated.json()["attributes"] == {"材质": "PETG", "风格": "简约"}
    assert updated.json()["variants"][0]["suggested_price"] == 6.09
    listed = client.get("/api/erp/listing-drafts")
    assert [draft["id"] for draft in listed.json()] == [created["id"]]


def test_title_review_reports_length_and_punctuation_issues_without_blocking_draft(client) -> None:
    response = client.post(
        "/api/erp/listing-drafts",
        json={"title": "Too short, with punctuation"},
    )

    assert response.status_code == 201
    assert response.json()["title_review"] == {
        "length": 27,
        "length_ok": False,
        "has_punctuation": True,
        "valid": False,
    }


def test_platform_and_dianxiaomi_push_endpoints_are_reserved(client) -> None:
    draft = client.post("/api/erp/listing-drafts", json={}).json()

    platform = client.post(f"/api/erp/listing-drafts/{draft['id']}/push/platform-draft")
    dianxiaomi = client.post(
        f"/api/erp/listing-drafts/{draft['id']}/push/dianxiaomi-collection"
    )

    assert platform.status_code == 501
    assert platform.json()["target"] == "platform_draft_box"
    assert dianxiaomi.status_code == 501
    assert dianxiaomi.json()["target"] == "dianxiaomi_collection"


def test_product_edit_page_renders_and_drafts_are_database_rows(client, db_session) -> None:
    page = client.get("/product-edit")
    assert page.status_code == 200
    assert "商品刊登工作台" in page.text
    assert "SKU" in page.text

    saved = client.post("/api/erp/listing-drafts", json={"title": "模板检查"})
    assert saved.status_code == 201
    assert db_session.get(ProductListingDraft, saved.json()["id"]) is not None
