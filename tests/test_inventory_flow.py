from decimal import Decimal
from pathlib import Path
from zipfile import ZipFile

from sqlalchemy import select

from app.db.models import (
    CommodityProduct,
    InventoryStock,
    InventoryTransaction,
    Warehouse,
)
from app.services.inventory import (
    find_low_stock,
    find_out_of_stock,
    receive_stock,
    reserve_order_stock,
    search_commodity_products,
    ship_reserved_order,
)
from scripts.seed_inventory_data import scan_archived_products, seed_inventory_data


def _warehouse_and_product(db_session, *, sku: str = "3DESP32_0018_N16R8"):
    warehouse = Warehouse(code="WH_TX", name="塘厦仓库", is_default=True)
    product = CommodityProduct(
        sku=sku,
        name_zh="电池仓支架",
        name_en="Battery holder",
        product_type="SINGLE",
        cost_price=Decimal("2.5000"),
        length_mm=Decimal("32.00"),
        width_mm=Decimal("18.00"),
        height_mm=Decimal("16.00"),
        net_weight_g=Decimal("7.250"),
        filament_type="PLA",
        sliced_weight_g=Decimal("9.500"),
        print_duration_minutes=Decimal("44.00"),
        source_channel="NAS_ARCHIVE",
    )
    db_session.add_all([warehouse, product])
    db_session.flush()
    return warehouse, product


def test_product_can_be_searched_by_native_3d_specs(db_session):
    _warehouse_and_product(db_session)

    matches = search_commodity_products(
        db_session,
        keyword="Battery",
        product_type="SINGLE",
        filament_type="pla",
        min_length_mm=Decimal("30"),
        max_length_mm=Decimal("35"),
        min_weight_g=Decimal("7"),
        max_weight_g=Decimal("8"),
    )

    assert [product.sku for product in matches] == ["3DESP32_0018_N16R8"]


def test_exact_sku_lookup_is_case_insensitive_and_preserves_stored_code(db_session):
    _warehouse_and_product(db_session, sku="TARS-Grey 1Pc")

    matches = search_commodity_products(db_session, sku="tars-grey 1pc")

    assert [product.sku for product in matches] == ["TARS-Grey 1Pc"]


def test_print_receipt_order_reservation_and_shipment_keep_balances(db_session):
    warehouse, product = _warehouse_and_product(db_session)
    receipt = receive_stock(
        db_session,
        warehouse_id=warehouse.id,
        product_id=product.id,
        quantity=8,
        unit_cost=Decimal("2.5000"),
        reference_no="PRINT-001",
    )
    stock = reserve_order_stock(
        db_session,
        warehouse_id=warehouse.id,
        product_id=product.id,
        quantity=3,
    )
    shipment = ship_reserved_order(
        db_session,
        warehouse_id=warehouse.id,
        product_id=product.id,
        quantity=2,
        reference_no="ORDER-001",
    )

    assert receipt.transaction_type == "3D打印入库"
    assert (receipt.quantity_before, receipt.quantity_after, receipt.quantity_change) == (0, 8, 8)
    assert (stock.total_quantity, stock.reserved_quantity, stock.available_quantity) == (6, 1, 5)
    assert shipment.transaction_type == "订单出库"
    assert (shipment.quantity_before, shipment.quantity_after, shipment.quantity_change) == (8, 6, -2)
    assert db_session.scalar(select(InventoryTransaction).where(InventoryTransaction.id == shipment.id))


def test_order_reservation_rejects_shortage_and_low_stock_alerts_work(db_session):
    warehouse, product = _warehouse_and_product(db_session)
    empty_product = CommodityProduct(sku="EMPTY-1", name_zh="缺货商品")
    stock = InventoryStock(
        warehouse_id=warehouse.id,
        product_id=product.id,
        total_quantity=2,
        reserved_quantity=0,
        available_quantity=2,
        in_transit_quantity=0,
        safety_stock_min=3,
    )
    db_session.add_all([empty_product, stock])
    db_session.flush()
    empty_stock = InventoryStock(
        warehouse_id=warehouse.id,
        product_id=empty_product.id,
        total_quantity=0,
        reserved_quantity=0,
        available_quantity=0,
        in_transit_quantity=0,
        safety_stock_min=1,
    )
    db_session.add(empty_stock)
    db_session.flush()

    low_stock_ids = {item.id for item in find_low_stock(db_session, warehouse_id=warehouse.id)}
    assert {stock.id, empty_stock.id} <= low_stock_ids
    assert [item.id for item in find_out_of_stock(db_session, warehouse_id=warehouse.id)] == [
        empty_stock.id
    ]
    try:
        reserve_order_stock(
            db_session,
            warehouse_id=warehouse.id,
            product_id=product.id,
            quantity=3,
        )
    except ValueError as exc:
        assert "insufficient" in str(exc)
    else:
        raise AssertionError("reservation should reject a shortage")


def test_nas_seed_scans_3mf_gallery_and_creates_warehouse_stock(db_session, tmp_path: Path):
    root = tmp_path / "nas"
    product_dir = root / "3DESP32_0018_N16R8"
    product_dir.mkdir(parents=True)
    model_path = product_dir / "3DESP32_0018_N16R8.3mf"
    model_xml = b"""<?xml version='1.0' encoding='UTF-8'?>
    <model unit='millimeter' xmlns='http://schemas.microsoft.com/3dmanufacturing/core/2015/02'>
      <resources><object id='1' type='model'><mesh><vertices>
        <vertex x='0' y='0' z='0'/><vertex x='32' y='18' z='16'/>
      </vertices></mesh></object></resources>
      <metadata name='Title'>Battery holder</metadata>
    </model>"""
    with ZipFile(model_path, "w") as archive:
        archive.writestr("3D/3dmodel.model", model_xml)
        archive.writestr("Metadata/project_settings.config", '{"filament_type": ["PLA"]}')
    (product_dir / "01.jpg").write_bytes(b"image")

    scanned = scan_archived_products(root)
    summary = seed_inventory_data(root, _session_factory(db_session), initial_stock=2)

    assert len(scanned) == 1
    assert scanned[0].dimensions_mm == (Decimal("32.00"), Decimal("18.00"), Decimal("16.00"))
    assert summary.products_created == 1
    assert summary.stock_rows_created == 1
    repeated = seed_inventory_data(root, _session_factory(db_session), initial_stock=5)
    assert repeated.products_created == 0
    assert repeated.products_updated == 1
    assert repeated.stock_rows_created == 0
    product = db_session.scalar(
        select(CommodityProduct).where(CommodityProduct.sku == "3DESP32_0018_N16R8")
    )
    # The seed factory uses a separate session against the same test database.
    assert product is not None
    assert product.gallery_json == [str(product_dir / "01.jpg")]
    assert product.length_mm == Decimal("32.00")
    assert product.filament_type == "PLA"
    seeded_stock = db_session.scalar(
        select(InventoryStock).where(InventoryStock.product_id == product.id)
    )
    assert seeded_stock is not None
    assert (seeded_stock.total_quantity, seeded_stock.available_quantity) == (2, 2)


def _session_factory(db_session):
    from sqlalchemy.orm import sessionmaker

    return sessionmaker(bind=db_session.get_bind(), autoflush=False, expire_on_commit=False)
