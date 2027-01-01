from io import BytesIO
from datetime import datetime, timezone
from decimal import Decimal
from zipfile import ZIP_DEFLATED, ZipFile

from sqlalchemy import select

from app.db.models import (
    CommodityProduct,
    InventoryStock,
    ProcurementOrderAudit,
    ProcurementSkuMapping,
    PurchasingOrder,
    PurchasingOrderItem,
    SalesOrder,
    SalesOrderItem,
    Warehouse,
)
from app.services.procurement_sku_mappings import parse_mapping_file


def seed_mapping(db, *, store="North Shop", sku="AE-RED", default=True):
    warehouse = Warehouse(code="WH-PROC", name="Procurement warehouse", is_default=True)
    product = CommodityProduct(sku="ERP-RED-01", name_zh="Red widget", cost_price=Decimal("2.5"))
    db.add_all([warehouse, product])
    db.flush()
    stock = InventoryStock(
        warehouse_id=warehouse.id,
        product_id=product.id,
        total_quantity=1,
        reserved_quantity=0,
        available_quantity=1,
        in_transit_quantity=0,
        safety_stock_min=5,
    )
    db.add(stock)
    mapping = ProcurementSkuMapping(
        product_id=product.id,
        store_name=store,
        listing_product_id="LIST-100",
        platform_sku=sku,
        variant_key="red / small",
        source_offer_id="16881234",
        source_offer_url="https://detail.1688.com/offer/16881234.html",
        source_item_title="Red widgets in bulk",
        spec_values={"color": "red", "size": "small"},
        unit_price=Decimal("2.5000"),
        currency="CNY",
        moq=6,
        supplier_name="Shenzhen parts",
        wangwang="seller-1688",
        is_active=True,
        is_default=default,
    )
    db.add(mapping)
    db.commit()
    return warehouse, product, mapping


def test_procurement_page_exposes_demand_mapping_and_bulk_import_controls(client):
    response = client.get("/procurement")
    assert response.status_code == 200
    assert 'id="proc-demand-rows"' in response.text
    assert 'id="proc-mapping-rows"' in response.text
    assert 'id="mapping-form"' in response.text
    assert 'id="proc-mapping-import-commit"' in response.text


def test_mapping_crud_and_default_source_is_unique(client, db_session):
    _, product, mapping = seed_mapping(db_session)
    second = client.post(
        "/api/procurement/mappings",
        json={
            "product_id": product.id,
            "store_name": mapping.store_name,
            "listing_product_id": "LIST-100",
            "platform_sku": mapping.platform_sku,
            "variant_key": mapping.variant_key,
            "source_offer_id": "16889999",
            "source_offer_url": "https://detail.1688.com/offer/16889999.html",
            "unit_price": 2.25,
            "moq": 1,
            "supplier_name": "Backup supplier",
        },
    )
    assert second.status_code == 201, second.text
    assert second.json()["is_default"] is False

    promoted = client.patch(
        f"/api/procurement/mappings/{second.json()['id']}", json={"is_default": True}
    )
    assert promoted.status_code == 200, promoted.text
    db_session.expire_all()
    mappings = list(
        db_session.scalars(
            select(ProcurementSkuMapping).where(
                ProcurementSkuMapping.store_name == mapping.store_name,
                ProcurementSkuMapping.platform_sku == mapping.platform_sku,
            )
        )
    )
    assert sum(row.is_default for row in mappings) == 1
    assert next(row for row in mappings if row.id == second.json()["id"]).is_default

    listed = client.get("/api/procurement/mappings", params={"sku": mapping.platform_sku})
    assert listed.status_code == 200
    assert len(listed.json()) == 2
    deleted = client.delete(f"/api/procurement/mappings/{mapping.id}")
    assert deleted.status_code == 204


def test_mapping_import_preview_reports_bad_rows_and_commits_valid_rows(client, db_session):
    _, product, _ = seed_mapping(db_session)
    rows = [
        {
            "product_id": product.id,
            "store_name": "North Shop",
            "listing_product_id": "LIST-100",
            "platform_sku": "AE-BLUE",
            "variant_key": "blue",
            "source_offer_id": "16885555",
            "source_item_title": "Blue widgets",
            "spec_values": {"color": "blue"},
            "unit_price": 3.15,
            "moq": 2,
            "supplier_name": "Blue supplier",
            "is_default": True,
        },
        {
            "product_id": 999999,
            "store_name": "North Shop",
            "platform_sku": "AE-MISSING",
            "source_offer_url": "https://detail.1688.com/offer/999.html",
            "unit_price": 1,
            "supplier_name": "Missing product supplier",
        },
    ]
    preview = client.post("/api/procurement/mappings/import/preview", json={"rows": rows})
    assert preview.status_code == 200, preview.text
    assert not preview.json()["rows"][0]["errors"]
    assert "不存在" in " ".join(preview.json()["rows"][1]["errors"])

    imported = client.post("/api/procurement/mappings/import/commit", json={"rows": rows})
    assert imported.status_code == 200, imported.text
    assert (imported.json()["created"], imported.json()["skipped"]) == (1, 1)
    mapping = db_session.scalar(
        select(ProcurementSkuMapping).where(ProcurementSkuMapping.platform_sku == "AE-BLUE")
    )
    assert mapping is not None and mapping.is_default
    assert mapping.source_offer_url == "https://detail.1688.com/offer/16885555.html"


def test_demand_workbench_creates_draft_records_manual_order_and_reconciles(client, db_session):
    warehouse, product, mapping = seed_mapping(db_session)
    pending_jit = SalesOrder(order_no="AE-JIT-1", store_name=mapping.store_name, order_type="JIT", status="PENDING_SHIP")
    pending_stock = SalesOrder(order_no="AE-STOCK-1", store_name=mapping.store_name, order_type="备货", status="PENDING_SHIP")
    shipped = SalesOrder(order_no="AE-SHIPPED", store_name=mapping.store_name, order_type="JIT", status="SHIPPED")
    db_session.add_all([pending_jit, pending_stock, shipped])
    db_session.flush()
    db_session.add_all(
        [
            SalesOrderItem(order_id=pending_jit.id, product_id=product.id, sku=mapping.platform_sku, product_title="Red", quantity=3),
            SalesOrderItem(order_id=pending_stock.id, product_id=product.id, sku=mapping.platform_sku, product_title="Red", quantity=2),
            SalesOrderItem(order_id=shipped.id, product_id=product.id, sku=mapping.platform_sku, product_title="Red", quantity=7),
        ]
    )
    db_session.commit()

    demand = client.get("/api/procurement/workbench", params={"warehouse_id": warehouse.id})
    assert demand.status_code == 200, demand.text
    row = demand.json()["items"][0]
    assert (row["pending_shipment_quantity"], row["low_stock_quantity"]) == (5, 4)
    assert row["recommended_quantity"] == 9
    assert Decimal(row["estimated_cost"]) == Decimal("22.5000")

    draft = client.post(
        "/api/procurement/workbench/orders",
        json={"mapping_id": mapping.id, "warehouse_id": warehouse.id, "quantity": 9},
    )
    assert draft.status_code == 201, draft.text
    assert draft.json()["status"] == "draft"
    assert draft.json()["supplier_offer_url"] == mapping.source_offer_url
    detail = client.get(f"/api/procurement/orders/{draft.json()['id']}").json()
    item = detail["items"][0]
    ordered = client.post(
        f"/api/procurement/orders/{draft.json()['id']}/record-order",
        json={
            "external_order_id": "1688-PO-777",
            "ordered_at": datetime(2026, 12, 30, 3, 0, tzinfo=timezone.utc).isoformat(),
            "items": [{"item_id": item["id"], "quantity": 8, "unit_price": "2.7500"}],
        },
    )
    assert ordered.status_code == 200, ordered.text
    assert (ordered.json()["status"], ordered.json()["external_order_id"]) == ("pending_arrival", "1688-PO-777")
    assert Decimal(ordered.json()["total_amount"]) == Decimal("22.00")
    stock = db_session.scalar(select(InventoryStock).where(InventoryStock.product_id == product.id))
    assert stock.in_transit_quantity == 8

    repeated = client.post(
        f"/api/procurement/orders/{draft.json()['id']}/record-order",
        json={
            "external_order_id": "1688-PO-777",
            "ordered_at": datetime(2026, 12, 30, 3, 0, tzinfo=timezone.utc).isoformat(),
            "items": [{"item_id": item["id"], "quantity": 8, "unit_price": "2.7500"}],
        },
    )
    assert repeated.status_code == 200
    db_session.refresh(stock)
    assert stock.in_transit_quantity == 8

    receipt = {
        "items": [{"item_id": item["id"], "quantity": 8, "zone_name": "A", "shelf_code": "A-01"}],
        "idempotency_key": "receive-run-777",
    }
    received = client.post(f"/api/procurement/orders/{draft.json()['id']}/receive", json=receipt)
    assert received.status_code == 200, received.text
    assert received.json()["status"] == "completed"
    replayed = client.post(f"/api/procurement/orders/{draft.json()['id']}/receive", json=receipt)
    assert replayed.status_code == 200
    db_session.refresh(stock)
    assert (stock.total_quantity, stock.available_quantity, stock.in_transit_quantity) == (9, 9, 0)

    reconciled = client.post(f"/api/procurement/orders/{draft.json()['id']}/reconcile")
    assert reconciled.status_code == 200
    assert reconciled.json()["status"] == "reconciled"
    assert client.post(f"/api/procurement/orders/{draft.json()['id']}/reconcile").json()["status"] == "reconciled"
    audit = list(db_session.scalars(select(ProcurementOrderAudit).where(ProcurementOrderAudit.po_id == draft.json()["id"])))
    assert [event.event_type for event in audit] == [
        "draft_created",
        "supplier_order_recorded",
        "inventory_received",
        "inventory_reconciled",
    ]


def test_purchase_record_derivation_is_idempotent_and_never_defaults(client, db_session):
    warehouse, product, mapping = seed_mapping(db_session, default=False)
    order = PurchasingOrder(
        po_number="PO-HISTORY-001",
        supplier_name="History supplier",
        target_warehouse_id=warehouse.id,
        status="completed",
        items=[],
    )
    sales = SalesOrder(order_no="AE-HIST-1", store_name="History Shop", status="PENDING_SHIP")
    db_session.add_all([order, sales])
    db_session.flush()
    order.items = [
        PurchasingOrderItem(
            product_id=product.id,
            supplier_sku_title="Green / medium",
            supplier_product_url="https://detail.1688.com/offer/771122.html",
            quantity_ordered=2,
            unit_price=Decimal("4.2500"),
        )
    ]
    db_session.add(SalesOrderItem(order_id=sales.id, product_id=product.id, sku="AE-GREEN", product_title="Green", quantity=2))
    db_session.commit()

    derived = client.post("/api/procurement/mappings/derive-from-purchases")
    assert derived.status_code == 200, derived.text
    assert derived.json()["created_count"] == 1
    candidate = db_session.scalar(select(ProcurementSkuMapping).where(ProcurementSkuMapping.platform_sku == "AE-GREEN"))
    assert candidate is not None
    assert candidate.is_default is False
    assert candidate.source_offer_id == "771122"
    second = client.post("/api/procurement/mappings/derive-from-purchases")
    assert second.status_code == 200
    assert second.json()["created_count"] == 0


def test_csv_and_xlsx_file_preview_are_supported(client, db_session):
    _, product, _ = seed_mapping(db_session)
    csv_bytes = (
        "product_id,store_name,listing_product_id,platform_sku,source_offer_id,unit_price,moq,supplier_name\n"
        f"{product.id},North Shop,LIST-100,AE-CSV,188811,1.25,2,CSV supplier\n"
    ).encode("utf-8")
    csv_preview = client.post(
        "/api/procurement/mappings/import/preview-file?filename=offer-mappings.csv",
        content=csv_bytes,
        headers={"Content-Type": "application/octet-stream"},
    )
    assert csv_preview.status_code == 200, csv_preview.text
    assert len(csv_preview.json()["rows"]) == 1
    assert csv_preview.json()["rows"][0]["errors"] == []

    string_cells = [
        "product_id",
        "store_name",
        "listing_product_id",
        "platform_sku",
        "source_offer_id",
        "unit_price",
        "moq",
        "supplier_name",
    ]
    data_cells = [str(product.id), "North Shop", "LIST-100", "AE-XLSX", "188812", "1.50", "3", "XLSX supplier"]

    def inline_row(number, values):
        cells = []
        for index, value in enumerate(values, start=1):
            column = ""
            current = index
            while current:
                current, remainder = divmod(current - 1, 26)
                column = chr(65 + remainder) + column
            cells.append(f'<c r="{column}{number}" t="inlineStr"><is><t>{value}</t></is></c>')
        return f'<row r="{number}">{"".join(cells)}</row>'

    workbook = BytesIO()
    with ZipFile(workbook, "w", ZIP_DEFLATED) as archive:
        archive.writestr(
            "xl/workbook.xml",
            '<workbook xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main" xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships"><sheets><sheet name="Mappings" sheetId="1" r:id="rId1"/></sheets></workbook>',
        )
        archive.writestr(
            "xl/_rels/workbook.xml.rels",
            '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships"><Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/worksheet" Target="worksheets/sheet1.xml"/></Relationships>',
        )
        archive.writestr(
            "xl/worksheets/sheet1.xml",
            '<worksheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main"><sheetData>'
            + inline_row(1, string_cells)
            + inline_row(2, data_cells)
            + "</sheetData></worksheet>",
        )
    xlsx_bytes = workbook.getvalue()
    parsed = parse_mapping_file("offer-mappings.xlsx", xlsx_bytes)
    assert parsed[0]["platform_sku"] == "AE-XLSX"
    xlsx_preview = client.post(
        "/api/procurement/mappings/import/preview-file?filename=offer-mappings.xlsx",
        content=xlsx_bytes,
        headers={"Content-Type": "application/octet-stream"},
    )
    assert xlsx_preview.status_code == 200, xlsx_preview.text
    assert xlsx_preview.json()["rows"][0]["errors"] == []
