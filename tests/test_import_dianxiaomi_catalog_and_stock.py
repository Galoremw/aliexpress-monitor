from __future__ import annotations

import csv
import json
from pathlib import Path
from types import SimpleNamespace
from zipfile import ZIP_DEFLATED, ZipFile
from xml.etree import ElementTree
from datetime import datetime, timedelta, timezone

import pytest

from app.db.models import CommodityProduct, Warehouse
from scripts.import_dianxiaomi_catalog_and_stock import (
    ImportDataError,
    _load_source_pair,
    _validate_commit_approval,
    build_import_plan,
    database_import_preview,
    product_upsert_values,
    stock_upsert_values,
)


def _excel_column(index: int) -> str:
    result = ""
    while index:
        index, remainder = divmod(index - 1, 26)
        result = chr(65 + remainder) + result
    return result


def _write_xlsx(path: Path, headers: list[str], rows: list[dict[str, str]], *, grouped: bool = False) -> None:
    ns_main = "http://schemas.openxmlformats.org/spreadsheetml/2006/main"
    ns_rel = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"
    ns_package = "http://schemas.openxmlformats.org/package/2006/relationships"
    ElementTree.register_namespace("", ns_main)
    ElementTree.register_namespace("r", ns_rel)

    def append_row(sheet_data: ElementTree.Element, row_index: int, values: list[str]) -> None:
        row_node = ElementTree.SubElement(sheet_data, f"{{{ns_main}}}row", {"r": str(row_index)})
        for col_index, value in enumerate(values, start=1):
            if value == "":
                continue
            cell = ElementTree.SubElement(
                row_node,
                f"{{{ns_main}}}c",
                {"r": f"{_excel_column(col_index)}{row_index}", "t": "inlineStr"},
            )
            inline = ElementTree.SubElement(cell, f"{{{ns_main}}}is")
            text_node = ElementTree.SubElement(inline, f"{{{ns_main}}}t")
            text_node.text = value

    root = ElementTree.Element(f"{{{ns_main}}}worksheet")
    data = ElementTree.SubElement(root, f"{{{ns_main}}}sheetData")
    row_number = 1
    if grouped:
        append_row(data, row_number, ["Inventory"] * len(headers))
        row_number += 1
    append_row(data, row_number, headers)
    for record in rows:
        row_number += 1
        append_row(data, row_number, [record.get(header, "") for header in headers])

    workbook = ElementTree.Element(f"{{{ns_main}}}workbook")
    sheets = ElementTree.SubElement(workbook, f"{{{ns_main}}}sheets")
    ElementTree.SubElement(
        sheets,
        f"{{{ns_main}}}sheet",
        {"name": "Export", "sheetId": "1", f"{{{ns_rel}}}id": "rId1"},
    )
    relationships = ElementTree.Element(f"{{{ns_package}}}Relationships")
    ElementTree.SubElement(
        relationships,
        f"{{{ns_package}}}Relationship",
        {
            "Id": "rId1",
            "Type": f"{ns_rel}/worksheet",
            "Target": "worksheets/sheet1.xml",
        },
    )
    with ZipFile(path, "w", ZIP_DEFLATED) as archive:
        archive.writestr("xl/workbook.xml", ElementTree.tostring(workbook, encoding="utf-8"))
        archive.writestr(
            "xl/_rels/workbook.xml.rels", ElementTree.tostring(relationships, encoding="utf-8")
        )
        archive.writestr("xl/worksheets/sheet1.xml", ElementTree.tostring(root, encoding="utf-8"))


def _write_pair(
    directory: Path,
    name: str,
    headers: list[str],
    rows: list[dict[str, str]],
    *,
    grouped: bool = False,
) -> Path:
    csv_path = directory / f"{name}.csv"
    with csv_path.open("w", encoding="utf-8-sig", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=headers)
        writer.writeheader()
        writer.writerows(rows)
    _write_xlsx(csv_path.with_suffix(".xlsx"), headers, rows, grouped=grouped)
    return csv_path


def _fixture_sources(tmp_path: Path) -> dict[str, Path]:
    single_catalog = _write_pair(
        tmp_path,
        "single-catalog",
        ["sku(必填)", "中文名称", "英文名称", "采购参考价（RMB）", "长(cm)", "宽(cm)", "高(cm)", "商品净重（g）", "材质"],
        [
            {
                "sku(必填)": "S-1",
                "中文名称": "单品",
                "英文名称": "Single",
                "采购参考价（RMB）": "1.00",
                "长(cm)": "1",
                "宽(cm)": "2",
                "高(cm)": "3",
                "商品净重（g）": "4",
                "材质": "PLA",
            }
        ],
    )
    bundle_catalog = _write_pair(
        tmp_path,
        "bundle-catalog",
        ["SKU", "中文名称", "英文名称", "采购参考价", "长(cm)", "宽(cm)", "高(cm)", "包含的商品SKU", "数量", "材质"],
        [
            {"SKU": "B-CONFLICT", "中文名称": "组合冲突", "英文名称": "Conflict", "采购参考价": "2", "包含的商品SKU": "S-1", "数量": "1", "材质": "PLA"},
            {"SKU": "B-CONFLICT", "中文名称": "组合冲突", "英文名称": "Conflict", "采购参考价": "2", "包含的商品SKU": "S-2", "数量": "1", "材质": "PLA"},
            {"SKU": "B-OK", "中文名称": "无冲突组合", "英文名称": "Clear", "采购参考价": "3", "包含的商品SKU": "S-1", "数量": "2", "材质": "PLA"},
            {"SKU": "B-BAD", "中文名称": "库存不平组合", "英文名称": "Unbalanced", "采购参考价": "4", "包含的商品SKU": "S-1", "数量": "1", "材质": "PLA"},
        ],
    )
    single_stock = _write_pair(
        tmp_path,
        "single-stock",
        ["SKU", "仓库", "货架位", "库存量", "采购在途", "库内在途", "调拨在途", "未发", "占用", "可用库存", "安全库存量"],
        [
            {"SKU": "S-1", "仓库": "塘厦默认仓库", "货架位": "无货架位", "库存量": "10", "采购在途": "1", "库内在途": "2", "调拨在途": "0", "未发": "0", "占用": "2", "可用库存": "8", "安全库存量": "4"}
        ],
        grouped=True,
    )
    bundle_stock = _write_pair(
        tmp_path,
        "bundle-stock",
        ["SKU", "仓库", "货架位", "库存量", "未发", "占用", "可用库存"],
        [
            {"SKU": "B-CONFLICT", "仓库": "塘厦默认仓库", "货架位": "无货架位", "库存量": "3", "未发": "0", "占用": "0", "可用库存": "3"},
            {"SKU": "B-OK", "仓库": "塘厦默认仓库", "货架位": "无货架位", "库存量": "5", "未发": "0", "占用": "2", "可用库存": "3"},
            {"SKU": "B-BAD", "仓库": "塘厦默认仓库", "货架位": "无货架位", "库存量": "5", "未发": "0", "占用": "1", "可用库存": "3"},
        ],
        grouped=True,
    )
    return {
        "single_catalog": single_catalog,
        "bundle_catalog": bundle_catalog,
        "single_stock": single_stock,
        "bundle_stock": bundle_stock,
    }


def _plan(paths: dict[str, Path]):
    return build_import_plan(
        single_catalog_csv=paths["single_catalog"],
        bundle_catalog_csv=paths["bundle_catalog"],
        single_stock_csv=paths["single_stock"],
        bundle_stock_csv=paths["bundle_stock"],
        enforce_production_counts=False,
    )


def test_csv_xlsx_parsing_and_reconciliation(tmp_path: Path) -> None:
    paths = _fixture_sources(tmp_path)

    rows, metadata = _load_source_pair("single_stock", paths["single_stock"], None)

    assert len(rows) == 1
    assert metadata["headers_equal"] is True
    assert metadata["record_mismatches"] == 0
    assert len(metadata["csv_sha256"]) == 64
    assert len(metadata["xlsx_sha256"]) == 64


def test_conflicting_bundle_rows_and_related_stock_are_isolated(tmp_path: Path) -> None:
    plan = _plan(_fixture_sources(tmp_path))

    assert [product.sku for product in plan.products] == ["S-1", "B-OK", "B-BAD"]
    assert plan.counts["conflicting_bundle_sku_groups"] == 1
    assert plan.counts["conflicting_bundle_catalog_rows"] == 2
    assert plan.counts["bundle_stock_rows_excluded_for_catalog_conflict"] == 1
    conflict = next(item for item in plan.exceptions if item["type"] == "bundle_catalog_conflict")
    assert conflict["sku"] == "B-CONFLICT"
    assert [row["csv_line"] for row in conflict["rows"]] == [2, 3]
    assert {row["component_skus"] for row in conflict["rows"]} == {"S-1", "S-2"}


def test_identical_bundle_duplicate_is_deduplicated_without_conflict(tmp_path: Path) -> None:
    paths = _fixture_sources(tmp_path)
    headers = ["SKU", "中文名称", "英文名称", "采购参考价", "长(cm)", "宽(cm)", "高(cm)", "包含的商品SKU", "数量", "材质"]
    duplicate_rows = [
        {"SKU": "B-OK", "中文名称": "无冲突组合", "英文名称": "Clear", "采购参考价": "3", "包含的商品SKU": "S-1", "数量": "2", "材质": "PLA"},
        {"SKU": "B-OK", "中文名称": "无冲突组合", "英文名称": "Clear", "采购参考价": "3.0", "包含的商品SKU": "S-1", "数量": "2.0", "材质": "PLA"},
    ]
    _write_pair(tmp_path, "bundle-catalog", headers, duplicate_rows)
    _write_pair(
        tmp_path,
        "bundle-stock",
        ["SKU", "仓库", "货架位", "库存量", "未发", "占用", "可用库存"],
        [{"SKU": "B-OK", "仓库": "塘厦默认仓库", "货架位": "无货架位", "库存量": "5", "未发": "0", "占用": "2", "可用库存": "3"}],
        grouped=True,
    )

    plan = _plan(paths)

    assert [product.sku for product in plan.products if product.product_type == "BUNDLE"] == ["B-OK"]
    assert plan.counts["bundle_unique_skus"] == 1
    assert plan.counts["conflicting_bundle_sku_groups"] == 0


def test_upsert_plan_uses_stable_product_and_warehouse_stock_keys(tmp_path: Path) -> None:
    plan = _plan(_fixture_sources(tmp_path))

    keys = plan.idempotency_keys(warehouse_id=3)

    assert keys["products"] == ["S-1", "B-OK", "B-BAD"]
    assert keys["stocks"] == [(3, "S-1"), (3, "B-OK")]
    assert len(set(keys["products"])) == len(keys["products"])
    assert len(set(keys["stocks"])) == len(keys["stocks"])


def test_stock_balance_is_enforced_and_missing_transit_is_preserved(tmp_path: Path) -> None:
    plan = _plan(_fixture_sources(tmp_path))

    assert plan.counts["unbalanced_bundle_stock_rows"] == 1
    assert [(stock.total_quantity, stock.available_quantity, stock.reserved_quantity) for stock in plan.stocks] == [
        (10, 8, 2),
        (5, 3, 2),
    ]
    single_stock, bundle_stock = plan.stocks
    assert single_stock.in_transit_quantity == 3
    assert bundle_stock.in_transit_quantity is None
    insert_values, update_values = stock_upsert_values(bundle_stock, product_id=11)
    assert "in_transit_quantity" not in insert_values
    assert "in_transit_quantity" not in update_values
    assert insert_values["warehouse_id"] == 3
    assert update_values["available_quantity"] == 3


def test_csv_xlsx_mismatch_aborts_before_a_plan_is_created(tmp_path: Path) -> None:
    paths = _fixture_sources(tmp_path)
    headers = ["SKU", "仓库", "货架位", "库存量", "采购在途", "库内在途", "调拨在途", "未发", "占用", "可用库存", "安全库存量"]
    _write_xlsx(
        paths["single_stock"].with_suffix(".xlsx"),
        headers,
        [{"SKU": "S-1", "仓库": "塘厦默认仓库", "货架位": "无货架位", "库存量": "11", "采购在途": "1", "库内在途": "2", "调拨在途": "0", "未发": "0", "占用": "2", "可用库存": "8", "安全库存量": "4"}],
        grouped=True,
    )

    with pytest.raises(ImportDataError, match="content differs"):
        _plan(paths)


def test_unbalanced_single_stock_is_excluded(tmp_path: Path) -> None:
    paths = _fixture_sources(tmp_path)
    headers = ["SKU", "仓库", "货架位", "库存量", "采购在途", "库内在途", "调拨在途", "未发", "占用", "可用库存", "安全库存量"]
    row = {"SKU": "S-1", "仓库": "塘厦默认仓库", "货架位": "无货架位", "库存量": "11", "采购在途": "1", "库内在途": "2", "调拨在途": "0", "未发": "0", "占用": "2", "可用库存": "8", "安全库存量": "4"}
    _write_pair(tmp_path, "single-stock", headers, [row], grouped=True)

    plan = _plan(paths)

    assert plan.counts["unbalanced_single_stock_rows"] == 1
    assert plan.counts["single_stock_rows_accepted"] == 0
    assert any(item["type"] == "invalid_single_stock" for item in plan.exceptions)


def test_source_stock_case_mismatch_is_reported_without_normalizing_stored_sku(
    tmp_path: Path,
) -> None:
    paths = _fixture_sources(tmp_path)
    headers = [
        "SKU", "仓库", "货架位", "库存量", "采购在途", "库内在途", "调拨在途",
        "未发", "占用", "可用库存", "安全库存量",
    ]
    _write_pair(
        tmp_path,
        "single-stock",
        headers,
        [{
            "SKU": "s-1", "仓库": "塘厦默认仓库", "货架位": "无货架位",
            "库存量": "10", "采购在途": "1", "库内在途": "2", "调拨在途": "0",
            "未发": "0", "占用": "2", "可用库存": "8", "安全库存量": "4",
        }],
        grouped=True,
    )

    plan = _plan(paths)

    assert plan.products[0].sku == "S-1"
    assert not any(stock.sku.casefold() == "s-1" for stock in plan.stocks)
    conflict = next(
        item for item in plan.exceptions if item["type"] == "sku_normalization_conflict"
    )
    assert conflict["sku"] == "s-1"
    assert conflict["catalog_sku"] == "S-1"
    assert conflict["reason_codes"] == ["stock_catalog_case_mismatch"]
    assert plan.counts["case_normalization_stock_rows_excluded"] == 1


def test_case_only_catalog_collision_is_reported_and_excluded(tmp_path: Path) -> None:
    paths = _fixture_sources(tmp_path)
    headers = [
        "sku(必填)", "中文名称", "英文名称", "采购参考价（RMB）", "长(cm)",
        "宽(cm)", "高(cm)", "商品净重（g）", "材质",
    ]
    _write_pair(
        tmp_path,
        "single-catalog",
        headers,
        [
            {"sku(必填)": "S-1", "中文名称": "单品", "英文名称": "Single", "采购参考价（RMB）": "1", "长(cm)": "1", "宽(cm)": "2", "高(cm)": "3", "商品净重（g）": "4", "材质": "PLA"},
            {"sku(必填)": "s-1", "中文名称": "单品", "英文名称": "Single", "采购参考价（RMB）": "1", "长(cm)": "1", "宽(cm)": "2", "高(cm)": "3", "商品净重（g）": "4", "材质": "PLA"},
        ],
    )

    plan = _plan(paths)

    assert not any(product.sku.casefold() == "s-1" for product in plan.products)
    assert not any(stock.sku.casefold() == "s-1" for stock in plan.stocks)
    assert any(
        item["type"] == "sku_normalization_conflict"
        and item["sku_codes"] == ["S-1", "s-1"]
        for item in plan.exceptions
    )
    assert plan.counts["case_normalization_conflict_groups"] == 1


def test_database_preview_distinguishes_missing_zero_stock_from_existing_zero_stock(
    db_session, tmp_path: Path
) -> None:
    paths = _fixture_sources(tmp_path)
    stock_headers = [
        "SKU", "仓库", "货架位", "库存量", "采购在途", "库内在途", "调拨在途",
        "未发", "占用", "可用库存", "安全库存量",
    ]
    _write_pair(
        tmp_path,
        "single-stock",
        stock_headers,
        [{
            "SKU": "S-1", "仓库": "塘厦默认仓库", "货架位": "无货架位",
            "库存量": "0", "采购在途": "0", "库内在途": "0", "调拨在途": "0",
            "未发": "0", "占用": "0", "可用库存": "0", "安全库存量": "0",
        }],
        grouped=True,
    )
    db_session.add_all(
        [
            Warehouse(id=3, code="WH_TX", name="Target", is_default=True),
            CommodityProduct(sku="S-1", name_zh="S-1", product_type="SINGLE"),
        ]
    )
    db_session.flush()

    preview = database_import_preview(db_session, _plan(paths))
    stock_row = next(
        row for row in preview["rows"]
        if row.get("record_type") == "stock" and row.get("sku") == "S-1"
    )

    assert stock_row["status"] == "missing_stock_source_zero"
    assert stock_row["total"] == 0
    assert any(
        action["action"] == "insert_stock" and action["sku"] == "S-1"
        for action in preview["actions"]
    )
    assert len(preview["review_hash"]) == 64


def test_database_preview_blocks_case_normalization_conflict(tmp_path: Path, db_session) -> None:
    paths = _fixture_sources(tmp_path)
    db_session.add_all(
        [
            Warehouse(id=3, code="WH_TX", name="Target", is_default=True),
            CommodityProduct(sku="s-1", name_zh="s-1", product_type="SINGLE"),
        ]
    )
    db_session.flush()

    preview = database_import_preview(db_session, _plan(paths))

    assert any(
        conflict["type"] == "sku_normalization_conflict"
        and conflict["sku"] == "S-1"
        and conflict["stored_skus"] == ["s-1"]
        for conflict in preview["conflicts"]
    )
    assert not any(
        action.get("sku") == "S-1" and action["action"] == "insert_catalog"
        for action in preview["actions"]
    )


def test_commit_approval_requires_fresh_source_backup_and_review_hash() -> None:
    now = datetime.now(timezone.utc).replace(microsecond=0)
    args = SimpleNamespace(
        warehouse_code="WH_TX",
        confirm_authoritative_source=True,
        confirm_rollback=True,
        expected_review_hash="a" * 64,
        backup_reference="backup-2026-12-31",
        rollback_reference="restore-plan-2026-12-31",
        source_as_of=now.isoformat(),
        backup_as_of=now.isoformat(),
    )

    _validate_commit_approval(args)

    args.source_as_of = (now - timedelta(hours=25)).isoformat()
    with pytest.raises(ImportDataError, match="no more than 24 hours"):
        _validate_commit_approval(args)


def test_default_summary_promises_no_database_or_filesystem_writes(tmp_path: Path) -> None:
    plan = _plan(_fixture_sources(tmp_path))

    summary = plan.summary()

    assert summary["no_write_guarantee"] is True
    assert summary["database_connection_attempted"] is False
    assert summary["database_writes"] is False
    assert summary["filesystem_writes"] is False
    assert json.loads(json.dumps(summary, default=str))["mode"] == "dry_run"


def test_missing_chinese_name_uses_sku_for_insert_and_preserves_existing_name(tmp_path: Path) -> None:
    paths = _fixture_sources(tmp_path)
    headers = ["sku(必填)", "中文名称", "英文名称", "采购参考价（RMB）", "长(cm)", "宽(cm)", "高(cm)", "商品净重（g）", "材质"]
    _write_pair(
        tmp_path,
        "single-catalog",
        headers,
        [{"sku(必填)": "S-1", "中文名称": "", "英文名称": "", "采购参考价（RMB）": "1", "长(cm)": "1", "宽(cm)": "2", "高(cm)": "3", "商品净重（g）": "4", "材质": "PLA"}],
    )

    product = _plan(paths).products[0]
    insert_values, update_values = product_upsert_values(product)

    assert product.name_zh == "S-1"
    assert product.name_zh_fallback_to_sku is True
    assert insert_values["name_zh"] == "S-1"
    assert "name_zh" not in update_values
    assert "name_en" not in update_values


def test_missing_bundle_cost_uses_schema_insert_default_and_preserves_existing_cost(tmp_path: Path) -> None:
    paths = _fixture_sources(tmp_path)
    headers = ["SKU", "中文名称", "英文名称", "长(cm)", "宽(cm)", "高(cm)", "包含的商品SKU", "数量", "材质"]
    _write_pair(
        tmp_path,
        "bundle-catalog",
        headers,
        [
            {"SKU": "B-CONFLICT", "中文名称": "组合冲突", "英文名称": "Conflict", "包含的商品SKU": "S-1", "数量": "1", "材质": "PLA"},
            {"SKU": "B-CONFLICT", "中文名称": "组合冲突", "英文名称": "Conflict", "包含的商品SKU": "S-2", "数量": "1", "材质": "PLA"},
            {"SKU": "B-OK", "中文名称": "无冲突组合", "英文名称": "Clear", "包含的商品SKU": "S-1", "数量": "2", "材质": "PLA"},
            {"SKU": "B-BAD", "中文名称": "库存不平组合", "英文名称": "Unbalanced", "包含的商品SKU": "S-1", "数量": "1", "材质": "PLA"},
        ],
    )

    plan = _plan(paths)
    product = next(item for item in plan.products if item.sku == "B-OK")
    insert_values, update_values = product_upsert_values(product)

    assert product.cost_price == 0
    assert product.cost_price_from_source is False
    assert insert_values["cost_price"] == 0
    assert "cost_price" not in update_values


def test_negative_single_stock_is_excluded_but_source_aggregate_is_reported(tmp_path: Path) -> None:
    paths = _fixture_sources(tmp_path)
    catalog_headers = ["sku(必填)", "中文名称", "英文名称", "采购参考价（RMB）", "长(cm)", "宽(cm)", "高(cm)", "商品净重（g）", "材质"]
    _write_pair(
        tmp_path,
        "single-catalog",
        catalog_headers,
        [
            {"sku(必填)": "S-1", "中文名称": "单品", "英文名称": "Single", "采购参考价（RMB）": "1", "长(cm)": "1", "宽(cm)": "2", "高(cm)": "3", "商品净重（g）": "4", "材质": "PLA"},
            {"sku(必填)": "S-NEG", "中文名称": "负库存单品", "英文名称": "Negative", "采购参考价（RMB）": "1", "长(cm)": "1", "宽(cm)": "2", "高(cm)": "3", "商品净重（g）": "4", "材质": "PLA"},
        ],
    )
    stock_headers = ["SKU", "仓库", "货架位", "库存量", "采购在途", "库内在途", "调拨在途", "未发", "占用", "可用库存", "安全库存量"]
    _write_pair(
        tmp_path,
        "single-stock",
        stock_headers,
        [
            {"SKU": "S-1", "仓库": "塘厦默认仓库", "货架位": "无货架位", "库存量": "10", "采购在途": "1", "库内在途": "2", "调拨在途": "0", "未发": "0", "占用": "2", "可用库存": "8", "安全库存量": "4"},
            {"SKU": "S-NEG", "仓库": "塘厦默认仓库", "货架位": "无货架位", "库存量": "-1", "采购在途": "0", "库内在途": "0", "调拨在途": "0", "未发": "0", "占用": "0", "可用库存": "-1", "安全库存量": "0"},
        ],
        grouped=True,
    )

    plan = _plan(paths)

    assert plan.counts["single_stock_rows"] == 2
    assert plan.counts["single_stock_rows_accepted"] == 1
    assert plan.counts["invalid_single_stock_rows"] == 1
    assert plan.source_totals["single"]["total"] == 9
    assert [stock.sku for stock in plan.stocks if stock.product_type == "SINGLE"] == ["S-1"]
