from app.db.models import Product, Store


def test_compliance_template_inherits_missing_fields_and_draft_values_override(client) -> None:
    template = client.post(
        "/api/erp/listing-drafts/compliance-templates",
        json={
            "name": "Shop category defaults",
            "store_name": "North Shop",
            "category_path": "Home > Storage",
            "defaults": {
                "hs_code": "template-hs",
                "customs_name_en": "Storage accessory",
                "customs_name_zh": "收纳配件",
                "origin_country": "China",
                "material": "Polypropylene",
                "eu_responsible_person": {
                    "name": "Template contact",
                    "organization": "Template organization",
                    "country": "Germany",
                },
                "package_dimensions": {"length_cm": 12, "width_cm": 8, "height_cm": 5},
                "weight_adjustment": {"mode": "add_grams", "value": 50},
            },
            "responsible_person_options": [
                {
                    "option_id": "eu-contact-a",
                    "label": "EU contact A",
                    "person": {"name": "Template contact", "country": "Germany"},
                }
            ],
        },
    )
    assert template.status_code == 201, template.text
    template_id = template.json()["id"]
    listed_templates = client.get(
        "/api/erp/listing-drafts/compliance-templates",
        params={"store_name": "North Shop", "category_path": "Home > Storage"},
    )
    assert listed_templates.status_code == 200
    assert listed_templates.json()[0]["responsible_person_options"][0]["option_id"] == "eu-contact-a"

    draft = client.post(
        "/api/erp/listing-drafts",
        json={
            "store_name": "North Shop",
            "category_path": "Home > Storage",
            "compliance": {
                "hs_code": "draft-hs",
                "eu_responsible_person": {"name": "Draft contact"},
            },
            "packaging": {"total_weight_kg": 0.2},
        },
    )
    assert draft.status_code == 201, draft.text
    saved = draft.json()
    assert saved["compliance_template_id"] == template_id
    assert saved["compliance"]["hs_code"] == "draft-hs"
    assert saved["compliance"]["customs_name_en"] == "Storage accessory"
    assert saved["compliance"]["eu_responsible_person"] == {
        "name": "Draft contact",
        "organization": "Template organization",
        "country": "Germany",
    }
    assert saved["compliance"]["package_dimensions"]["length_cm"] == 12
    assert saved["outbound_payload"]["customs"]["declared_name_zh"] == "收纳配件"
    assert saved["outbound_payload"]["customs"]["shipping_weight_g"] == 250
    platform_push = client.post(
        f"/api/erp/listing-drafts/{saved['id']}/push/platform-draft"
    )
    dianxiaomi_push = client.post(
        f"/api/erp/listing-drafts/{saved['id']}/push/dianxiaomi-collection"
    )
    assert platform_push.status_code == 501
    assert "no listing API is called" in platform_push.json()["detail"]
    assert dianxiaomi_push.status_code == 200
    assert dianxiaomi_push.json()["status"] == "pending"
    assert dianxiaomi_push.json()["target"] == "collection_box"

    updated = client.put(
        f"/api/erp/listing-drafts/{saved['id']}",
        json={"compliance": {"customs_name_en": "Updated customs name"}},
    )
    assert updated.status_code == 200, updated.text
    assert updated.json()["compliance_template_id"] == template_id
    assert updated.json()["compliance"]["hs_code"] == "draft-hs"
    assert updated.json()["compliance"]["customs_name_en"] == "Updated customs name"

    cleared = client.post(
        "/api/erp/listing-drafts",
        json={
            "store_name": "North Shop",
            "category_path": "Home > Storage",
            "compliance": {"hs_code": None},
        },
    )
    assert cleared.status_code == 201, cleared.text
    assert cleared.json()["compliance"]["hs_code"] is None
    assert cleared.json()["compliance"]["customs_name_en"] == "Storage accessory"


def test_bot_product_update_inherits_shop_template_and_keeps_explicit_compliance(client, db_session) -> None:
    store = Store(name="Bot Shop", url="https://example.test/bot-shop")
    db_session.add(store)
    db_session.flush()
    product = Product(
        store_id=store.id,
        aliexpress_product_id="bot-product-1",
        url="https://www.aliexpress.com/item/1.html",
        title="Source item",
    )
    db_session.add(product)
    db_session.commit()
    template = client.post(
        "/api/erp/listing-drafts/compliance-templates",
        json={
            "store_name": "Bot Shop",
            "defaults": {"hs_code": "shop-default", "origin_country": "China"},
        },
    )
    assert template.status_code == 201, template.text

    response = client.post(
        f"/api/erp/products/{product.id}/update",
        json={
            "optimized_title": "Bot generated title",
            "compliance": {"origin_country": "Vietnam"},
        },
    )
    assert response.status_code == 200, response.text
    assert response.json()["compliance"]["hs_code"] == "shop-default"
    assert response.json()["compliance"]["origin_country"] == "Vietnam"


def test_category_template_applies_only_to_matching_category(client) -> None:
    template = client.post(
        "/api/erp/listing-drafts/compliance-templates",
        json={
            "category_path": "Electronics > Cables",
            "defaults": {"customs_name_en": "Cable accessory"},
        },
    )
    assert template.status_code == 201, template.text

    matching = client.post(
        "/api/erp/listing-drafts",
        json={"store_name": "Any Shop", "category_path": "Electronics > Cables"},
    )
    nonmatching = client.post(
        "/api/erp/listing-drafts",
        json={"store_name": "Any Shop", "category_path": "Home > Storage"},
    )
    assert matching.status_code == 201
    assert matching.json()["compliance"]["customs_name_en"] == "Cable accessory"
    assert nonmatching.status_code == 201
    assert nonmatching.json()["compliance"] == {}
