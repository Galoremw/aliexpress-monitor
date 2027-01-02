"""Import, validation, demand aggregation, and safe mapping derivation helpers."""

from __future__ import annotations

import csv
import io
import json
import re
import zipfile
from decimal import Decimal
from pathlib import PurePosixPath
from typing import Any
from urllib.parse import urlsplit
from xml.etree import ElementTree

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.db.models import (
    CommodityProduct,
    InventoryStock,
    ProcurementSkuMapping,
    PurchasingOrder,
    PurchasingOrderItem,
    SalesOrder,
    SalesOrderItem,
)


OFFER_ID_RE = re.compile(r"(?:/offer/|offerId=)([A-Za-z0-9_-]+)", re.IGNORECASE)
HEADER_ALIASES = {
    "商品 ID": "product_id",
    "商品ID": "product_id",
    "ERP 商品 ID": "product_id",
    "店铺": "store_name",
    "店铺名称": "store_name",
    "listing 商品 ID": "listing_product_id",
    "listing_product_id": "listing_product_id",
    "速卖通商品 ID": "listing_product_id",
    "平台 SKU": "platform_sku",
    "速卖通 SKU": "platform_sku",
    "sku": "platform_sku",
    "规格键": "variant_key",
    "variant": "variant_key",
    "1688 商品 ID": "source_offer_id",
    "offer_id": "source_offer_id",
    "1688 链接": "source_offer_url",
    "offer_url": "source_offer_url",
    "1688 商品标题": "source_item_title",
    "商品标题": "source_item_title",
    "1688 规格": "spec_values",
    "规格": "spec_values",
    "单价": "unit_price",
    "币种": "currency",
    "起订量": "moq",
    "供应商": "supplier_name",
    "旺旺": "wangwang",
    "备注": "notes",
    "启用": "is_active",
    "默认货源": "is_default",
}


def offer_id_from_url(url: str | None) -> str | None:
    if not url:
        return None
    match = OFFER_ID_RE.search(url)
    return match.group(1) if match else None


def validate_offer_url(value: str | None, offer_id: str | None) -> str:
    url = (value or "").strip()
    if not url and offer_id:
        url = f"https://detail.1688.com/offer/{offer_id}.html"
    if not url:
        raise ValueError("1688 offer ID or URL is required")
    parsed = urlsplit(url)
    host = (parsed.hostname or "").lower()
    if parsed.scheme not in {"http", "https"} or not (
        host == "1688.com" or host.endswith(".1688.com")
    ):
        raise ValueError("supplier offer URL must be an http(s) 1688.com link")
    return url


def normalize_import_rows(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    normalized = []
    for row in rows:
        item: dict[str, Any] = {}
        for key, value in row.items():
            name = str(key or "").strip()
            mapped = HEADER_ALIASES.get(name, name)
            item[mapped] = value
        if isinstance(item.get("spec_values"), str):
            raw_specs = item["spec_values"].strip()
            if raw_specs:
                try:
                    item["spec_values"] = json.loads(raw_specs)
                except json.JSONDecodeError:
                    # Preserve the raw cell so validation reports this row only.
                    item["spec_values"] = raw_specs
            else:
                item["spec_values"] = {}
        for flag in ("is_active", "is_default"):
            value = item.get(flag)
            if isinstance(value, str):
                normalized_flag = value.strip().lower()
                if normalized_flag in {"1", "true", "yes", "y", "是", "启用"}:
                    item[flag] = True
                elif normalized_flag in {"0", "false", "no", "n", "否", "停用", ""}:
                    item[flag] = False
        normalized.append(item)
    return normalized


def _xlsx_rows(content: bytes) -> list[list[Any]]:
    """Read the first worksheet from a basic XLSX workbook using the stdlib."""
    with zipfile.ZipFile(io.BytesIO(content)) as workbook:
        ns = {
            "m": "http://schemas.openxmlformats.org/spreadsheetml/2006/main",
            "r": "http://schemas.openxmlformats.org/officeDocument/2006/relationships",
            "p": "http://schemas.openxmlformats.org/package/2006/relationships",
        }
        shared: list[str] = []
        if "xl/sharedStrings.xml" in workbook.namelist():
            root = ElementTree.fromstring(workbook.read("xl/sharedStrings.xml"))
            for node in root.findall("m:si", ns):
                shared.append("".join(part.text or "" for part in node.findall(".//m:t", ns)))
        wb_root = ElementTree.fromstring(workbook.read("xl/workbook.xml"))
        first_sheet = wb_root.find("m:sheets/m:sheet", ns)
        if first_sheet is None:
            raise ValueError("XLSX workbook does not contain a worksheet")
        relation_id = first_sheet.attrib.get(f"{{{ns['r']}}}id")
        rel_root = ElementTree.fromstring(workbook.read("xl/_rels/workbook.xml.rels"))
        target = None
        for relation in rel_root.findall("p:Relationship", ns):
            if relation.attrib.get("Id") == relation_id:
                target = relation.attrib.get("Target")
                break
        if not target:
            raise ValueError("XLSX active worksheet could not be found")
        normalized_target = str(PurePosixPath(target.lstrip("/")))
        sheet_path = (
            normalized_target
            if normalized_target.startswith("xl/")
            else str(PurePosixPath("xl") / normalized_target)
        )
        root = ElementTree.fromstring(workbook.read(sheet_path))
        result: list[list[Any]] = []
        for row in root.findall(".//m:sheetData/m:row", ns):
            cells: list[Any] = []
            for cell in row.findall("m:c", ns):
                reference = cell.attrib.get("r", "A1")
                column = re.match(r"[A-Z]+", reference)
                column_index = 0
                if column:
                    for character in column.group(0):
                        column_index = column_index * 26 + ord(character) - ord("A") + 1
                while len(cells) < column_index:
                    cells.append("")
                value_node = cell.find("m:v", ns)
                value: Any = value_node.text if value_node is not None else ""
                if cell.attrib.get("t") == "s" and value != "":
                    value = shared[int(value)]
                elif cell.attrib.get("t") == "inlineStr":
                    value = "".join(part.text or "" for part in cell.findall(".//m:t", ns))
                cells[column_index - 1] = value
            result.append(cells)
        return result


def parse_mapping_file(filename: str, content: bytes) -> list[dict[str, Any]]:
    suffix = PurePosixPath(filename.lower()).suffix
    if suffix == ".csv":
        text = content.decode("utf-8-sig")
        reader = csv.DictReader(io.StringIO(text))
        if not reader.fieldnames:
            raise ValueError("CSV file needs a header row")
        return list(reader)
    if suffix == ".xlsx":
        rows = _xlsx_rows(content)
        if not rows:
            raise ValueError("XLSX file is empty")
        headers = [str(value or "").strip() for value in rows[0]]
        if not any(headers):
            raise ValueError("XLSX file needs a header row")
        return [
            {headers[index]: value for index, value in enumerate(row) if index < len(headers) and headers[index]}
            for row in rows[1:]
            if any(str(value or "").strip() for value in row)
        ]
    raise ValueError("only .csv and .xlsx files are supported")


def mapping_demand_rows(
    db: Session, *, warehouse_id: int | None = None
) -> list[dict[str, Any]]:
    mappings = list(
        db.scalars(
            select(ProcurementSkuMapping)
            .where(ProcurementSkuMapping.is_active.is_(True), ProcurementSkuMapping.is_default.is_(True))
            .order_by(ProcurementSkuMapping.store_name, ProcurementSkuMapping.platform_sku)
        )
    )
    if not mappings:
        return []

    demand_rows = db.execute(
        select(
            SalesOrder.store_name,
            SalesOrderItem.sku,
            func.sum(SalesOrderItem.quantity),
        )
        .join(SalesOrder, SalesOrder.id == SalesOrderItem.order_id)
        .where(
            SalesOrder.status.in_(("PENDING_ACCEPTANCE", "PENDING_SHIP")),
            SalesOrderItem.sku != "",
        )
        .group_by(SalesOrder.store_name, SalesOrderItem.sku)
    )
    sales_demand = {(store, sku): int(quantity or 0) for store, sku, quantity in demand_rows}

    stock_statement = select(InventoryStock).where(
        InventoryStock.product_id.in_({mapping.product_id for mapping in mappings})
    )
    if warehouse_id is not None:
        stock_statement = stock_statement.where(InventoryStock.warehouse_id == warehouse_id)
    low_stock: dict[int, int] = {}
    for stock in db.scalars(stock_statement):
        shortfall = max(0, stock.safety_stock_min - stock.available_quantity - stock.in_transit_quantity)
        low_stock[stock.product_id] = low_stock.get(stock.product_id, 0) + shortfall

    rows = []
    for mapping in mappings:
        product = mapping.product
        pending = sales_demand.get((mapping.store_name, mapping.platform_sku), 0)
        stock_need = low_stock.get(mapping.product_id, 0)
        demand_total = pending + stock_need
        if demand_total <= 0:
            continue
        recommended = max(demand_total, mapping.moq)
        rows.append(
            {
                "mapping_id": mapping.id,
                "store_name": mapping.store_name,
                "listing_product_id": mapping.listing_product_id,
                "platform_sku": mapping.platform_sku,
                "variant_key": mapping.variant_key,
                "product_id": mapping.product_id,
                "erp_sku": product.sku,
                "product_name": product.name_zh,
                "source_offer_id": mapping.source_offer_id,
                "source_offer_url": mapping.source_offer_url,
                "source_item_title": mapping.source_item_title,
                "supplier_name": mapping.supplier_name,
                "unit_price": mapping.unit_price,
                "currency": mapping.currency,
                "moq": mapping.moq,
                "pending_shipment_quantity": pending,
                "low_stock_quantity": stock_need,
                "recommended_quantity": recommended,
                "estimated_cost": mapping.unit_price * recommended,
            }
        )
    return rows


def mapping_candidates_from_purchases(db: Session) -> list[dict[str, Any]]:
    """Derive non-default candidates only from explicit 1688 item URLs and SKU links."""
    rows = db.execute(
        select(
            PurchasingOrderItem,
            PurchasingOrder,
            CommodityProduct,
            SalesOrder.store_name,
            SalesOrderItem.sku,
        )
        .join(PurchasingOrder, PurchasingOrder.id == PurchasingOrderItem.po_id)
        .join(CommodityProduct, CommodityProduct.id == PurchasingOrderItem.product_id)
        .join(SalesOrderItem, SalesOrderItem.product_id == PurchasingOrderItem.product_id)
        .join(SalesOrder, SalesOrder.id == SalesOrderItem.order_id)
        .where(
            PurchasingOrder.source_platform == "1688",
            PurchasingOrderItem.supplier_product_url.is_not(None),
            PurchasingOrderItem.supplier_product_url != "",
            SalesOrderItem.sku != "",
            SalesOrder.store_name != "",
        )
        .order_by(PurchasingOrderItem.id, SalesOrder.store_name, SalesOrderItem.sku)
    )
    candidates: dict[tuple[str, str, str], dict[str, Any]] = {}
    for item, order, product, store_name, platform_sku in rows:
        try:
            url = validate_offer_url(item.supplier_product_url, None)
        except ValueError:
            continue
        key = (store_name.strip(), platform_sku.strip(), url)
        if key in candidates:
            continue
        candidates[key] = {
            "product_id": product.id,
            "store_name": store_name.strip(),
            "listing_product_id": "",
            "platform_sku": platform_sku.strip(),
            "variant_key": "",
            "source_offer_id": offer_id_from_url(url),
            "source_offer_url": url,
            "source_item_title": item.supplier_sku_title or product.name_zh,
            "spec_values": {"supplier_variant": item.supplier_sku_title} if item.supplier_sku_title else {},
            "unit_price": item.unit_price,
            "currency": "CNY",
            "moq": 1,
            "supplier_name": order.supplier_name,
            "wangwang": None,
            "notes": f"Derived from purchasing order {order.po_number}; review before setting default.",
            "is_active": True,
            "is_default": False,
        }
    return list(candidates.values())
