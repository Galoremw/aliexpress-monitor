import csv
import io
from datetime import datetime, timezone
from decimal import Decimal
from pathlib import Path

import pytest
from alembic import command
from alembic.config import Config
from alembic.script import ScriptDirectory
from sqlalchemy import create_engine, event, inspect, select, text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.db.models import (
    CommodityProduct,
    InventoryStock,
    ProcurementSkuMapping,
    SalesOrder,
    SalesOrderItem,
    Warehouse,
)
from app.services.dianxiaomi_jit_csv_import import (
    EXPECTED_HEADERS,
    STATUS_VALUES,
    TEMPLATE_ID,
    import_dianxiaomi_jit_prep_csv,
    parse_dianxiaomi_jit_prep_csv,
)

IMPORT_URL = "/api/erp/orders/import/dianxiaomi-jit-prep-13col-v1"


def _row(
    order_no: str,
    *,
    sku: str = "SKU-JIT-1",
    status: str = "待接单",
    shipping_order_no: str = "SHIP-1",
    store_name: str = "North Shop",
) -> dict[str, str]:
    values = {
        EXPECTED_HEADERS[0]: order_no,
        EXPECTED_HEADERS[1]: shipping_order_no,
        EXPECTED_HEADERS[2]: store_name,
        EXPECTED_HEADERS[3]: "Weihai receiving warehouse",
        EXPECTED_HEADERS[4]: "Huizhou shipping warehouse",
        EXPECTED_HEADERS[5]: sku,
        EXPECTED_HEADERS[6]: f"Product {sku}",
        EXPECTED_HEADERS[7]: "2",
        EXPECTED_HEADERS[8]: "12.5000",
        EXPECTED_HEADERS[9]: "2026-12-31 08:57:00",
        EXPECTED_HEADERS[10]: "2027-01-01 23:59:00",
        EXPECTED_HEADERS[11]: "2027-01-09 23:59:00",
        EXPECTED_HEADERS[12]: status,
    }
    return values


def _csv_payload(*rows: dict[str, str]) -> bytes:
    output = io.StringIO(newline="")
    writer = csv.writer(output, lineterminator="\r\n")
    writer.writerow(EXPECTED_HEADERS)
    for row in rows:
        writer.writerow([row.get(header, "") for header in EXPECTED_HEADERS])
    return b"\xef\xbb\xbf" + output.getvalue().encode("utf-8")


def _add_product(db_session, sku: str = "SKU-JIT-1", cost: str = "4.2500") -> CommodityProduct:
    product = CommodityProduct(
        sku=sku,
        name_zh=f"Product {sku}",
        cost_price=Decimal(cost),
    )
    db_session.add(product)
    db_session.commit()
    return product


def test_synthetic_fixture_is_a_13_column_jit_prep_order(client):
    fixture_path = Path(__file__).parent / "fixtures" / "dianxiaomi_jit_prep_order_sample.csv"
    content = fixture_path.read_bytes()
    parsed = parse_dianxiaomi_jit_prep_csv(content, timezone_name="Asia/Shanghai")

    assert len(EXPECTED_HEADERS) == 13
    assert len(parsed) == 1
    assert parsed[0].status == "PENDING_SHIP"
    assert parsed[0].order_type == "JIT"
    assert parsed[0].shipping_order_no == "IOCN2612311048574912959084"
    assert parsed[0].items[0].sku == "3DESP32_0015_Orange"
    assert parsed[0].created_at == datetime(2026, 12, 31, 0, 57, tzinfo=timezone.utc)
    assert parsed[0].estimated_ship_at == datetime(2027, 1, 1, 15, 59, tzinfo=timezone.utc)
    assert parsed[0].deadline_at == datetime(2027, 1, 9, 15, 59, tzinfo=timezone.utc)

    response = client.post(
        "/api/erp/orders/import/dianxiaomi-jit-prep-13col-v1",
        content=content,
        headers={"content-type": "text/csv; charset=utf-8"},
    )
    assert response.status_code == 200, response.text
    assert response.json()["template"] == TEMPLATE_ID
    assert response.json()["orders_created"] == 1

    workbench = client.get("/api/erp/orders/workbench?keyword=PON2612313351205096")
    assert workbench.status_code == 200, workbench.text
    visible = workbench.json()["items"][0]
    assert visible["order_no"] == "PON2612313351205096"
    assert visible["shipping_order_no"] == "IOCN2612311048574912959084"
    assert visible["receiving_warehouse"] == "菜鸟AE威海003号优选仓"
    assert visible["shipping_warehouse"] == "惠州仓库"
    assert visible["items"][0]["sku"] == "3DESP32_0015_Orange"


def test_all_supported_native_statuses_map_without_conflation(client):
    rows = [
        _row(f"STATUS-{index}", status=source_status)
        for index, source_status in enumerate(STATUS_VALUES, start=1)
    ]
    response = client.post(
        "/api/erp/orders/import/dianxiaomi-jit-prep-13col-v1",
        content=_csv_payload(*rows),
    )
    assert response.status_code == 200, response.text

    workbench = client.get("/api/erp/orders/workbench?keyword=STATUS-")
    assert workbench.status_code == 200, workbench.text
    observed = {order["order_no"]: order["status"] for order in workbench.json()["items"]}
    assert observed == {
        f"STATUS-{index}": mapped_status
        for index, mapped_status in enumerate(STATUS_VALUES.values(), start=1)
    }
    assert observed["STATUS-1"] == "PENDING_ACCEPTANCE"
    assert workbench.json()["summary"]["pending_jit_orders"] == 2
    assert workbench.json()["summary"]["pending_ship_orders"] == 1
    for number, status in observed.items():
        export = client.get("/api/erp/orders/export", params={"status": status})
        assert export.status_code == 200
        _, row = csv.reader(io.StringIO(export.content.decode("utf-8-sig")))
        assert (row[0], row[-1]) == (number, status)


def test_repeated_import_updates_in_place_and_is_idempotent(client, db_session):
    product = _add_product(db_session)
    payload = _csv_payload(_row("IDEMPOTENT-1"))

    first = client.post(
        "/api/erp/orders/import/dianxiaomi-jit-prep-13col-v1", content=payload
    )
    assert first.status_code == 200, first.text
    first_result = first.json()
    db_session.expire_all()
    order = db_session.scalar(select(SalesOrder).where(SalesOrder.order_no == "IDEMPOTENT-1"))
    assert order is not None
    assert len(order.items) == 1
    order_id = order.id
    updated_at = order.updated_at
    item_id = order.items[0].id
    assert order.items[0].product_id == product.id
    assert order.items[0].cost_price == Decimal("4.2500")
    assert order.items[0].total_supply_amount == Decimal("25.0000")
    assert order.items[0].total_cost_amount == Decimal("8.5000")

    second = client.post(
        "/api/erp/orders/import/dianxiaomi-jit-prep-13col-v1", content=payload
    )
    assert second.status_code == 200, second.text
    second_result = second.json()
    db_session.expire_all()
    order = db_session.scalar(select(SalesOrder).where(SalesOrder.order_no == "IDEMPOTENT-1"))

    assert first_result["orders_created"] == 1
    assert first_result["items_created"] == 1
    assert second_result["orders_unchanged"] == 1
    assert second_result["items_unchanged"] == 1
    assert second_result["orders_created"] == 0
    assert order is not None and order.id == order_id
    assert order.updated_at == updated_at
    assert [item.id for item in order.items] == [item_id]
    assert db_session.scalar(select(SalesOrder).where(SalesOrder.order_no == "IDEMPOTENT-1")) is not None
    assert db_session.scalar(
        select(SalesOrderItem).where(SalesOrderItem.order_id == order_id)
    ).id == item_id


@pytest.mark.parametrize(("store", "order_type"), [("Other Shop", "JIT"), ("North Shop", "备货")])
def test_conflict_rejects_whole_file_before_any_order_is_written(client, db_session, store, order_type):
    existing = SalesOrder(order_no="EXISTING", store_name=store, order_type=order_type)
    db_session.add(existing)
    db_session.commit()

    response = client.post(
        "/api/erp/orders/import/dianxiaomi-jit-prep-13col-v1",
        content=_csv_payload(
            _row("NEW-BEFORE-CONFLICT"),
            _row("EXISTING", store_name="North Shop"),
        ),
    )

    assert response.status_code == 422, response.text
    assert db_session.scalar(
        select(SalesOrder).where(SalesOrder.order_no == "NEW-BEFORE-CONFLICT")
    ) is None
    db_session.refresh(existing)
    assert existing.store_name == store
    assert existing.order_type == order_type


def test_import_route_rolls_back_database_failure_after_flush(client, db_session):
    assert client.post(IMPORT_URL, content=_csv_payload(_row("KEEP-OLD"))).status_code == 200

    def fail_after_flush(_session, _flush_context):
        raise RuntimeError("injected failure after SQL flush")

    event.listen(db_session, "after_flush_postexec", fail_after_flush)
    try:
        with pytest.raises(RuntimeError, match="injected failure"):
            client.post(
                "/api/erp/orders/import/dianxiaomi-jit-prep-13col-v1",
                content=_csv_payload(_row("ROLLBACK-AFTER-FLUSH"), _row("KEEP-OLD", status="已完成")),
            )
    finally:
        event.remove(db_session, "after_flush_postexec", fail_after_flush)

    assert db_session.execute(select(SalesOrder.order_no, SalesOrder.status)).all() == [
        ("KEEP-OLD", "PENDING_ACCEPTANCE")
    ]
    assert db_session.scalars(select(SalesOrderItem.sku)).all() == ["SKU-JIT-1"]


def test_service_flushes_without_committing_and_preserves_partial_lines(db_session):
    product = _add_product(db_session)
    first = import_dianxiaomi_jit_prep_csv(
        db_session, _csv_payload(_row("MULTI"), _row("MULTI", sku="OTHER")), timezone_name="Asia/Shanghai"
    )
    assert (first["orders_created"], first["items_created"]) == (1, 2)
    db_session.commit()
    original = db_session.scalars(select(SalesOrderItem).order_by(SalesOrderItem.id)).all()
    ids = [item.id for item in original]
    product.cost_price = Decimal("9")
    db_session.commit()

    update = _row("MULTI", sku="sku-jit-1")
    update.update({"货品数量": "4", "供货单价": "8.99"})
    result = import_dianxiaomi_jit_prep_csv(db_session, _csv_payload(update), timezone_name="Asia/Shanghai")
    assert (result["orders_updated"], result["items_updated"], result["items_created"]) == (1, 1, 0)
    db_session.expire_all()
    items = db_session.scalars(select(SalesOrderItem).order_by(SalesOrderItem.id)).all()
    assert [line.id for line in items] == ids
    assert items[0].total_supply_amount == Decimal("35.9600")
    assert items[0].total_cost_amount == Decimal("17.0000")
    assert items[1].sku == "OTHER" and items[1].quantity == 2
    db_session.rollback()
    assert db_session.get(SalesOrderItem, ids[0]).quantity == 2


def test_csv_supplies_missing_gsp_price_and_preserves_fulfillment_and_tracking(client, db_session):
    _add_product(db_session)
    sync = client.post("/api/managed-orders/sync", json={
        "source_url": "https://csp.aliexpress.com/",
        "orders": [{
            "order_number": "GSP-1",
            "store_name": "North Shop",
            "fulfillment_status": "待组包发货",
            "items": [{"merchant_sku": "SKU-JIT-1", "quantity": 2}],
        }],
    })
    assert sync.status_code == 200 and sync.json()["unpriced_item_count"] == 1
    order = db_session.scalars(select(SalesOrder)).one()
    item_id = order.items[0].id
    order.tracking_number = "CARRIER-1"
    db_session.commit()

    payload = _csv_payload(_row("GSP-1", status="待接单"))
    result = client.post(IMPORT_URL, content=payload)
    assert result.status_code == 200 and result.json()["items_updated"] == 1
    db_session.expire_all()
    workbench = client.get("/api/erp/orders/workbench?status=PENDING_ACCEPTANCE").json()
    visible, = workbench["items"]
    assert visible["fulfillment_status"] == "待组包发货"
    assert visible["tracking_number"] == "CARRIER-1"
    assert visible["shipping_order_no"] == "SHIP-1"
    line, = visible["items"]
    assert line["id"] == item_id and line["supply_price_known"] is True
    assert Decimal(line["supply_price"]) == Decimal("12.50")
    assert Decimal(workbench["summary"]["estimated_gross_profit"]) == Decimal("16.50")
    assert client.post(IMPORT_URL, content=payload).json()["orders_unchanged"] == 1


def test_conflicting_existing_sku_lines_are_never_guessed(client, db_session):
    existing = SalesOrder(order_no="AMBIGUOUS", order_type="JIT", store_name="North Shop")
    existing.items = [SalesOrderItem(sku=sku, quantity=1) for sku in ("SKU-JIT-1", "sku-jit-1")]
    db_session.add(existing)
    db_session.commit()
    result = client.post(IMPORT_URL, content=_csv_payload(_row("NEW"), _row("AMBIGUOUS")))
    assert result.status_code == 422 and "ambiguous" in result.json()["detail"]
    assert db_session.scalars(select(SalesOrder.order_no)).all() == ["AMBIGUOUS"]
    assert [item.quantity for item in existing.items] == [1, 1]


def test_invalid_cost_or_ambiguous_product_aborts_batch(client, db_session):
    _add_product(db_session, cost="500000")
    payload = _csv_payload(_row("NEW", sku="OTHER"), _row("BAD-COST"))
    with pytest.raises(ValueError, match="total cost"):
        import_dianxiaomi_jit_prep_csv(db_session, payload, timezone_name="Asia/Shanghai")
    assert not db_session.new and not db_session.dirty
    result = client.post(IMPORT_URL, content=payload)
    assert result.status_code == 422 and "total cost" in result.json()["detail"]
    assert db_session.scalar(select(SalesOrder.id)) is None

    _add_product(db_session, sku="sku-jit-1")
    result = client.post(IMPORT_URL, content=payload)
    assert result.status_code == 422 and "ambiguous product" in result.json()["detail"]
    assert db_session.scalar(select(SalesOrder.id)) is None


def _raw_csv(header: list[str], *rows: list[str], bom: bool = True) -> bytes:
    output = io.StringIO(newline="")
    writer = csv.writer(output, lineterminator="\r\n")
    writer.writerow(header)
    for row in rows:
        writer.writerow(row)
    encoded = output.getvalue().encode("utf-8")
    return (b"\xef\xbb\xbf" + encoded) if bom else encoded


def _row_values(order_no: str, **overrides: str) -> list[str]:
    row = _row(order_no)
    row.update(overrides)
    return [row[header] for header in EXPECTED_HEADERS]


def _reordered_headers() -> list[str]:
    headers = list(EXPECTED_HEADERS)
    headers[0], headers[1] = headers[1], headers[0]
    return headers


@pytest.mark.parametrize(
    ("payload", "detail_fragment"),
    [
        pytest.param(
            _raw_csv(_reordered_headers(), _row_values("BAD-ORDER")),
            "headers do not match",
            id="reordered-header",
        ),
        pytest.param(
            _raw_csv(list(EXPECTED_HEADERS[:12]), _row_values("BAD-12COL")[:12]),
            "headers do not match",
            id="12-column-header",
        ),
        pytest.param(
            _raw_csv(list(EXPECTED_HEADERS) + ["备注"], _row_values("BAD-14COL") + ["x"]),
            "headers do not match",
            id="14-column-header",
        ),
        pytest.param(
            _raw_csv(list(EXPECTED_HEADERS), _row_values("BAD-NO-BOM"), bom=False),
            "byte-order mark",
            id="missing-bom",
        ),
        pytest.param(
            _raw_csv(list(EXPECTED_HEADERS), _row_values("BAD-SHORT-ROW")[:12]),
            "expected exactly 13 columns",
            id="short-row",
        ),
        pytest.param(
            _raw_csv(
                list(EXPECTED_HEADERS),
                _row_values("GOOD-BEFORE-BAD-STATUS"),
                _row_values("BAD-STATUS", **{EXPECTED_HEADERS[12]: "已发货"}),
            ),
            "unsupported 订单状态",
            id="unsupported-status",
        ),
        pytest.param(
            _raw_csv(
                list(EXPECTED_HEADERS),
                _row_values("BAD-DATE", **{EXPECTED_HEADERS[9]: "2026/12/31 08:57"}),
            ),
            "YYYY-MM-DD HH:MM:SS",
            id="bad-created-at",
        ),
        pytest.param(
            _raw_csv(list(EXPECTED_HEADERS), _row_values("OVERFLOW", **{"供货单价": "500000.0000"})),
            "outside the supported range",
            id="line-total-overflow",
        ),
        pytest.param(
            _raw_csv(
                list(EXPECTED_HEADERS),
                _row_values("BAD-QTY", **{EXPECTED_HEADERS[7]: "0"}),
            ),
            "outside the supported range",
            id="zero-quantity",
        ),
        pytest.param(
            _raw_csv(
                list(EXPECTED_HEADERS),
                _row_values("DUP-SKU"),
                _row_values("DUP-SKU", **{EXPECTED_HEADERS[5]: "sku-jit-1"}),
            ),
            "duplicate order/SKU pair",
            id="case-insensitive-duplicate-sku",
        ),
        pytest.param(
            _raw_csv(
                list(EXPECTED_HEADERS),
                _row_values("CONFLICT-ORDER"),
                _row_values(
                    "CONFLICT-ORDER",
                    **{EXPECTED_HEADERS[5]: "SKU-JIT-2", EXPECTED_HEADERS[12]: "待发货"},
                ),
            ),
            "order-level fields conflict",
            id="order-level-conflict",
        ),
    ],
)
def test_non_contract_files_are_rejected_without_writes(client, db_session, payload, detail_fragment):
    response = client.post(IMPORT_URL, content=payload)

    assert response.status_code == 422, response.text
    assert detail_fragment in response.json()["detail"]
    assert db_session.scalar(select(SalesOrder.id).limit(1)) is None
    assert db_session.scalar(select(SalesOrderItem.id).limit(1)) is None


def test_upload_limit_applies_to_declared_and_streamed_size(client, db_session, monkeypatch):
    monkeypatch.setattr("app.api.erp_orders.MAX_CSV_BYTES", 10)
    payload = _csv_payload(_row("TOO-LARGE"))
    assert client.post(IMPORT_URL, content=payload).status_code == 413
    assert client.post(IMPORT_URL, content=iter([payload[:5], payload[5:]])).status_code == 413
    assert db_session.scalar(select(SalesOrder.id)) is None


def test_only_optional_prep_fields_can_be_blank(client):
    row = _row("OPTIONAL", shipping_order_no="")
    row.update({"收货仓库": "", "发货仓库": "", "预计发货时间": "", "最晚到仓时间": ""})
    assert client.post(IMPORT_URL, content=_csv_payload(row)).status_code == 200
    visible, = client.get("/api/erp/orders/workbench").json()["items"]
    for field in ("shipping_order_no", "receiving_warehouse", "shipping_warehouse", "estimated_ship_at", "deadline_at"):
        assert visible[field] is None
    row["创建时间"] = ""
    assert client.post(IMPORT_URL, content=_csv_payload(row)).status_code == 422


def test_status_mapping_is_exact_and_includes_pending_acceptance():
    assert STATUS_VALUES == {
        "待接单": "PENDING_ACCEPTANCE",
        "待发货": "PENDING_SHIP",
        "待收货": "WAITING_RECEIPT",
        "部分收货": "PARTIALLY_RECEIVED",
        "已完成": "COMPLETED",
        "已取消": "CANCELED",
        "已终止": "TERMINATED",
    }
    assert len(set(STATUS_VALUES.values())) == len(STATUS_VALUES)
    check_sql = next(
        str(constraint.sqltext)
        for constraint in SalesOrder.__table__.constraints
        if constraint.name == "ck_sales_orders_status"
    )
    for mapped_status in STATUS_VALUES.values():
        assert f"'{mapped_status}'" in check_sql


def test_reimport_with_status_change_updates_same_order_and_line(client, db_session):
    first = client.post(IMPORT_URL, content=_csv_payload(_row("TRANSITION-1", status="待接单")))
    assert first.status_code == 200, first.text
    order = db_session.scalar(select(SalesOrder).where(SalesOrder.order_no == "TRANSITION-1"))
    assert order is not None and order.status == "PENDING_ACCEPTANCE"
    order_id, item_id = order.id, order.items[0].id

    second = client.post(IMPORT_URL, content=_csv_payload(_row("TRANSITION-1", status="待发货")))
    assert second.status_code == 200, second.text
    result = second.json()
    assert (result["orders_updated"], result["orders_created"], result["orders_unchanged"]) == (1, 0, 0)
    assert (result["items_unchanged"], result["items_created"]) == (1, 0)

    db_session.expire_all()
    orders = list(db_session.scalars(select(SalesOrder).where(SalesOrder.order_no == "TRANSITION-1")))
    assert len(orders) == 1
    assert orders[0].id == order_id
    assert orders[0].status == "PENDING_SHIP"
    assert [item.id for item in orders[0].items] == [item_id]


def test_pending_acceptance_orders_are_visible_in_erp_and_procurement_demand(client, db_session):
    warehouse = Warehouse(code="WH-JIT", name="JIT warehouse", is_default=True)
    product = CommodityProduct(sku="ERP-JIT-01", name_zh="JIT widget", cost_price=Decimal("2.5"))
    db_session.add_all([warehouse, product])
    db_session.flush()
    db_session.add(
        InventoryStock(
            warehouse_id=warehouse.id,
            product_id=product.id,
            total_quantity=0,
            reserved_quantity=0,
            available_quantity=0,
            in_transit_quantity=0,
            safety_stock_min=0,
        )
    )
    db_session.add(
        ProcurementSkuMapping(
            product_id=product.id,
            store_name="North Shop",
            listing_product_id="LIST-JIT",
            platform_sku="SKU-JIT-1",
            variant_key="default",
            source_offer_id="16880001",
            source_offer_url="https://detail.1688.com/offer/16880001.html",
            source_item_title="JIT widget source",
            spec_values={},
            unit_price=Decimal("2.5000"),
            currency="CNY",
            moq=1,
            supplier_name="JIT supplier",
            is_active=True,
            is_default=True,
        )
    )
    db_session.commit()

    response = client.post(
        IMPORT_URL,
        content=_csv_payload(
            _row("ACCEPT-1", status="待接单"),
            _row("DONE-1", status="已完成"),
        ),
    )
    assert response.status_code == 200, response.text

    filtered = client.get("/api/erp/orders/workbench", params={"status": "PENDING_ACCEPTANCE"})
    assert filtered.status_code == 200, filtered.text
    assert [order["order_no"] for order in filtered.json()["items"]] == ["ACCEPT-1"]
    visible = filtered.json()["items"][0]
    assert visible["order_type"] == "JIT"
    assert visible["estimated_ship_at"] is not None
    assert visible["deadline_at"] is not None

    summary = client.get("/api/erp/orders/summary")
    assert summary.status_code == 200, summary.text
    assert summary.json()["pending_jit_orders"] == 1

    rejected_filter = client.get("/api/erp/orders/workbench", params={"status": "待接单"})
    assert rejected_filter.status_code == 422

    demand = client.get("/api/procurement/workbench", params={"warehouse_id": warehouse.id})
    assert demand.status_code == 200, demand.text
    rows = [row for row in demand.json()["items"] if row.get("platform_sku") == "SKU-JIT-1"]
    assert rows and rows[0]["pending_shipment_quantity"] == 2

    page = client.get("/orders")
    assert page.status_code == 200
    assert 'value="PENDING_ACCEPTANCE">待接单' in page.text
    assert 'id="dianxiaomiJitImportForm"' in page.text
    assert 'id="syncGspOrders"' in page.text


def test_open_platform_sync_route_is_blocked_and_writes_nothing(client, db_session):
    response = client.post("/api/erp/orders/sync")

    assert response.status_code == 503
    body = response.json()
    assert body["code"] == "DIANXIAOMI_OPEN_API_SYNC_UNAVAILABLE"
    assert body["manual_import_template"] == TEMPLATE_ID
    assert db_session.scalar(select(SalesOrder.id).limit(1)) is None


def test_migration_chain_is_linear_through_jit_prep_revisions():
    script = ScriptDirectory.from_config(Config("alembic.ini"))

    assert len(script.get_heads()) == 1
    assert script.get_revision("20270102_0034").down_revision == "20270102_0033"
    assert script.get_revision("20270102_0033").down_revision == "20270102_0032"
    assert script.get_revision("20270102_0032").down_revision == "20261231_0029"


def test_jit_prep_migrations_upgrade_and_downgrade_on_sqlite(tmp_path: Path, monkeypatch):
    database_url = f"sqlite:///{(tmp_path / 'jit-prep-migration.db').as_posix()}"
    monkeypatch.setenv("DATABASE_URL", database_url)

    from app.core.config import get_settings

    get_settings.cache_clear()
    config = Config("alembic.ini")
    try:
        command.upgrade(config, "20270102_0032")
        engine = create_engine(database_url)
        with engine.begin() as connection:
            connection.execute(text(
                """INSERT INTO sales_orders
                   (order_no, store_name, order_type, status, fulfillment_status, created_at, updated_at)
                   VALUES ('PRE-0033', 'North Shop', 'JIT', 'PENDING_SHIP', '待组包发货',
                           CURRENT_TIMESTAMP, CURRENT_TIMESTAMP)"""
            ))
            connection.execute(text(
                """INSERT INTO sales_order_items
                   (order_id, sku, product_title, quantity, supply_price, supply_price_known, created_at)
                   SELECT id, 'EXISTING-SKU', 'Existing', 1, 0, false, CURRENT_TIMESTAMP
                   FROM sales_orders WHERE order_no = 'PRE-0033'"""
            ))
        engine.dispose()

        gsp_row = text(
            """SELECT status, fulfillment_status, sku, supply_price_known
               FROM sales_orders JOIN sales_order_items ON sales_order_items.order_id = sales_orders.id
               WHERE order_no = 'PRE-0033'"""
        )
        expected = ("PENDING_SHIP", "待组包发货", "EXISTING-SKU", False)
        command.upgrade(config, "20270102_0034")
        engine = create_engine(database_url)
        with engine.begin() as connection:
            columns = {column["name"] for column in inspect(connection).get_columns("sales_orders")}
            assert {
                "shipping_order_no",
                "receiving_warehouse",
                "shipping_warehouse",
                "estimated_ship_at",
            } <= columns
            assert connection.execute(gsp_row).one() == expected
            assert connection.execute(text("PRAGMA foreign_key_check")).all() == []
        with Session(engine) as session:
            payload = _csv_payload(*[_row(f"POST-{status}", status=status) for status in STATUS_VALUES])
            result = import_dianxiaomi_jit_prep_csv(session, payload, timezone_name="Asia/Shanghai")
            assert result["orders_created"] == 7
            session.commit()
            repeat = import_dianxiaomi_jit_prep_csv(session, payload, timezone_name="Asia/Shanghai")
            assert repeat["orders_unchanged"] == repeat["items_unchanged"] == 7
        with pytest.raises(IntegrityError), engine.begin() as connection:
            connection.execute(text(
                """INSERT INTO sales_orders (order_no, store_name, order_type, status, created_at, updated_at)
                VALUES ('BAD-STATUS', 'North Shop', 'JIT', 'UNKNOWN', CURRENT_TIMESTAMP, CURRENT_TIMESTAMP)"""
            ))
        with pytest.raises(RuntimeError, match="JIT preparation statuses"):
            command.downgrade(config, "20270102_0032")
        with engine.begin() as connection:
            assert connection.execute(text("SELECT version_num FROM alembic_version")).scalar_one() == "20270102_0034"
            assert connection.execute(
                text("SELECT status FROM sales_orders WHERE order_no = 'POST-待接单'")
            ).scalar_one() == "PENDING_ACCEPTANCE"
            connection.execute(text(
                """DELETE FROM sales_order_items WHERE order_id IN
                   (SELECT id FROM sales_orders WHERE order_no LIKE 'POST-%')"""
            ))
            connection.execute(text("DELETE FROM sales_orders WHERE order_no LIKE 'POST-%'"))
        engine.dispose()

        command.downgrade(config, "20270102_0032")
        engine = create_engine(database_url)
        with engine.begin() as connection:
            columns = {column["name"] for column in inspect(connection).get_columns("sales_orders")}
            assert "shipping_order_no" not in columns
            assert "estimated_ship_at" not in columns
            assert connection.execute(gsp_row).one() == expected
            assert connection.execute(
                text("SELECT order_no FROM sales_orders")
            ).scalars().all() == ["PRE-0033"]
        with pytest.raises(IntegrityError), engine.begin() as connection:
            connection.execute(text(
                """INSERT INTO sales_orders (order_no, store_name, order_type, status, created_at, updated_at)
                VALUES ('OLD-SCHEMA', 'North Shop', 'JIT', 'PENDING_ACCEPTANCE', CURRENT_TIMESTAMP, CURRENT_TIMESTAMP)"""
            ))
        engine.dispose()
    finally:
        get_settings.cache_clear()
