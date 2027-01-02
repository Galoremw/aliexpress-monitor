import pytest
from pydantic import ValidationError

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


def test_listing_push_contract_is_save_only_and_queues_when_unconfigured(client, db_session, monkeypatch) -> None:
    from app.api import erp
    from app.core.config import Settings
    from app.db.models import ListingDianxiaomiHandoff

    monkeypatch.setattr(erp, "get_settings", lambda: Settings())
    draft = client.post(
        "/api/erp/listing-drafts",
        json={"variants": [{"variant_name": "Blue", "sku_code": "SKU-1", "stock": 2}]},
    ).json()

    platform = client.post(f"/api/erp/listing-drafts/{draft['id']}/push/platform-draft")
    dianxiaomi = client.post(
        f"/api/erp/listing-drafts/{draft['id']}/push/dianxiaomi-collection"
    )

    assert platform.status_code == 501
    assert "no listing API is called" in platform.json()["detail"]
    assert dianxiaomi.status_code == 200
    result = dianxiaomi.json()
    assert result["status"] == "pending"
    assert result["target"] == "collection_box"
    handoff = db_session.get(ListingDianxiaomiHandoff, result["handoff_id"])
    assert handoff is not None
    assert handoff.payload_json["save_only"] is True
    assert handoff.payload_json["draft_only"] is True
    assert handoff.payload_json["publish"] is False
    assert set(handoff.payload_json["variants"][0]) == {
        "variant_name", "sku_code", "supply_cost", "suggested_price", "stock", "image_url"
    }
    assert "sku_fragment" not in handoff.payload_json["variants"][0]
    assert "barcode" not in handoff.payload_json["variants"][0]
    repeated = client.post(
        f"/api/erp/listing-drafts/{draft['id']}/push/dianxiaomi-collection"
    )
    assert repeated.json()["handoff_id"] == result["handoff_id"]
    assert db_session.query(ListingDianxiaomiHandoff).count() == 1
    saved = client.get(f"/api/erp/listing-drafts/{draft['id']}").json()
    assert saved["platform_push_status"] == "not_connected"
    assert saved["dianxiaomi_push_status"] == "pending"


def test_product_edit_page_renders_and_drafts_are_database_rows(client, db_session) -> None:
    page = client.get("/product-edit")
    assert page.status_code == 200
    assert "商品刊登工作台" in page.text
    assert "SKU" in page.text

    saved = client.post("/api/erp/listing-drafts", json={"title": "模板检查"})
    assert saved.status_code == 201
    assert db_session.get(ProductListingDraft, saved.json()["id"]) is not None


def test_dianxiaomi_bridge_requires_explicit_save_only_ack_and_exports_allowlisted_fields(client, monkeypatch) -> None:
    from app.api import erp
    from app.core.config import Settings
    from app.services import listing_push

    settings = Settings(
        base_url="https://erp.example.test",
        dianxiaomi_listing_api_url="https://bridge.example.test/listings",
        dianxiaomi_listing_api_token="bridge-token",
    )
    monkeypatch.setattr(erp, "get_settings", lambda: settings)
    monkeypatch.setattr(listing_push, "get_settings", lambda: settings)
    monkeypatch.setattr(
        listing_push.socket,
        "getaddrinfo",
        lambda *args, **kwargs: [(2, 1, 6, "", ("8.8.8.8", args[1]))],
    )
    draft = client.post(
        "/api/erp/listing-drafts",
        json={
            "title": "Bridge draft",
            "variants": [{
                "variant_name": "Blue",
                "sku_code": "SKU-1",
                "sku_fragment": "BLUE",
                "supply_cost": 2,
                "stock": 2,
                "image_url": "https://cdn.example.test/blue.png",
            }],
            "images": [{"url": "https://cdn.example.test/main.png", "role": "main_white"}],
        },
    ).json()
    captured = {}

    def fake_post(url, payload, token, *, idempotency_key, timeout=20):
        captured.update(url=url, payload=payload, token=token, key=idempotency_key)
        return {
            "status": "saved",
            "target": "collection_box",
            "save_only": True,
            "draft_only": True,
            "publish": False,
            "external_id": "dxm-77",
        }

    monkeypatch.setattr(listing_push, "_post_json", fake_post)
    response = client.post(f"/api/erp/listing-drafts/{draft['id']}/push/dianxiaomi-collection")

    assert response.status_code == 200
    assert response.json()["status"] == "saved"
    assert response.json()["external_id"] == "dxm-77"
    assert captured["token"] == "bridge-token"
    assert captured["payload"]["publish"] is False
    assert captured["payload"]["save_only"] is True
    assert captured["payload"]["draft_only"] is True
    assert set(captured["payload"]) == {
        "source", "target", "save_only", "draft_only", "publish", "draft_id",
        "platform", "store_name", "title", "category_path", "attributes",
        "variants", "images", "packaging", "logistics", "selling_points",
        "desktop_description", "mobile_description", "source_base_url",
    }
    assert set(captured["payload"]["variants"][0]) == {
        "variant_name", "sku_code", "supply_cost", "suggested_price", "stock", "image_url"
    }
    assert "sku_fragment" not in captured["payload"]["variants"][0]
    assert "barcode" not in captured["payload"]["variants"][0]
    assert captured["payload"]["images"][0]["url"] == "https://cdn.example.test/main.png"

def test_sku_generation_preserves_manual_values_and_provenance(client) -> None:
    draft = client.post(
        "/api/erp/listing-drafts",
        json={
            "sku_config": {"shop_prefix": "shop", "model_code": "model 01"},
            "variants": [
                {"variant_name": "Red / Large", "sku_fragment": "Red / Large"},
                {"variant_name": "Manual", "sku_code": "CUSTOM-1"},
            ],
        },
    ).json()

    generated = client.post(f"/api/erp/listing-drafts/{draft['id']}/generate-skus")

    assert generated.status_code == 200
    assert generated.json()["variants"][0]["sku_code"] == "SHOP-MODEL-01-RED-LARGE"
    assert generated.json()["variants"][0]["sku_code_generated"] is True
    assert "_sku_generated_value" not in str(generated.json()["outbound_payload"])
    assert "_sku_generated_source" not in str(generated.json()["outbound_payload"])
    assert generated.json()["variants"][1]["sku_code"] == "CUSTOM-1"
    assert generated.json()["variants"][1]["sku_code_generated"] is False

    saved = client.put(
        f"/api/erp/listing-drafts/{draft['id']}",
        json={
            "sku_config": {"shop_prefix": "shop", "model_code": "model 01"},
            "variants": [
                {"variant_name": "Red / Large", "sku_fragment": "Red / Large", "sku_code": "SHOP-MODEL-01-RED-LARGE"},
                {"variant_name": "Manual", "sku_code": "CUSTOM-1"},
            ],
        },
    )
    assert saved.status_code == 200
    assert saved.json()["variants"][0]["sku_code_generated"] is True
    assert saved.json()["variants"][1]["sku_code_generated"] is False

    edited = client.put(
        f"/api/erp/listing-drafts/{draft['id']}",
        json={
            "sku_config": {"shop_prefix": "shop", "model_code": "model 01"},
            "variants": [
                {"variant_name": "Red / Large", "sku_fragment": "Red / Large", "sku_code": "CUSTOM-RED"},
                {"variant_name": "Manual", "sku_code": "CUSTOM-1"},
            ],
            "clear_generated_sku_indexes": [0],
        },
    )
    assert edited.status_code == 200
    assert edited.json()["variants"][0]["sku_code_generated"] is False
    assert "barcode" not in edited.json()["variants"][0]

def test_sku_generation_rejects_duplicate_generated_values_without_saving(client) -> None:
    draft = client.post(
        "/api/erp/listing-drafts",
        json={
            "sku_config": {"shop_prefix": "shop", "model_code": "model"},
            "variants": [{"variant_name": "Same"}, {"variant_name": "Same"}],
        },
    ).json()

    response = client.post(f"/api/erp/listing-drafts/{draft['id']}/generate-skus")

    assert response.status_code == 422
    stored = client.get(f"/api/erp/listing-drafts/{draft['id']}").json()
    assert [variant["sku_code"] for variant in stored["variants"]] == ["", ""]

def test_barcode_fields_remain_unconfigured(client) -> None:
    response = client.post(
        "/api/erp/listing-drafts",
        json={"variants": [{"variant_name": "Blue", "barcode": "1234567890123"}]},
    )

    assert response.status_code == 422

def test_listing_handoff_status_rejects_unallowlisted_publish_flags() -> None:
    from app.api.schemas import ListingDianxiaomiHandoffStatusRequest

    with pytest.raises(ValidationError):
        ListingDianxiaomiHandoffStatusRequest.model_validate(
            {
                "status": "SUCCEEDED",
                "target": "collection_box",
                "save_only": True,
                "draft_only": True,
                "publish": False,
                "published": True,
            }
        )

def test_listing_image_upload_is_private_and_signature_checked(client, monkeypatch, tmp_path) -> None:
    from types import SimpleNamespace
    from app.services import listing_images

    monkeypatch.setattr(
        listing_images,
        "get_settings",
        lambda: SimpleNamespace(listing_image_upload_dir=str(tmp_path / "private" / "{draft_id}")),
    )
    draft = client.post("/api/erp/listing-drafts", json={}).json()
    png = b"\x89PNG\r\n\x1a\n" + b"test-image-data"

    uploaded = client.post(
        f"/api/erp/listing-drafts/{draft['id']}/images",
        files={"file": ("main.png", png, "image/png")},
    )

    assert uploaded.status_code == 201
    result = uploaded.json()
    assert result["size"] == len(png)
    assert (tmp_path / "private" / str(draft["id"]) / result["filename"]).is_file()
    preview = client.get(result["url"])
    assert preview.status_code == 200
    assert preview.content == png
    assert preview.headers["cache-control"] == "private, no-store"
    assert client.get(
        f"/static/uploads/listing/{draft['id']}/{result['filename']}"
    ).status_code == 404

    invalid = client.post(
        f"/api/erp/listing-drafts/{draft['id']}/images",
        files={"file": ("fake.png", b"not-an-image", "image/png")},
    )
    assert invalid.status_code == 415
