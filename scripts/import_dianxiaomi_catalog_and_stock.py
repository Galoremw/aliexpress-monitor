"""Reconcile and optionally import Dianxiaomi catalog and WH_TX stock exports.

The default mode is an offline dry run: it reads only the supplied CSV/XLSX
files, prints a reconciliation summary, and never opens a database connection
or writes a file. ``--database-dry-run`` adds a read-only, row-level database
preview. ``--commit`` requires the preview hash, fresh source and backup times,
and explicit source, warehouse, backup, and rollback confirmations.
"""

from __future__ import annotations

import argparse
import csv
import hashlib
import json
import posixpath
import re
import sys
from collections import defaultdict
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from decimal import Decimal, InvalidOperation
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))
from typing import Any, Iterable, Mapping, Sequence
from zipfile import BadZipFile, ZipFile
from xml.etree import ElementTree


WAREHOUSE_ID = 3
WAREHOUSE_CODE = "WH_TX"
SOURCE_WAREHOUSE_LABEL = "塘厦默认仓库"
NO_SHELF_LABEL = "无货架位"
SINGLE_STOCK_CONTROLS = {"total": 2095, "available": 1975, "reserved": 120}
EXPECTED_SINGLE_PRODUCTS = 2617
EXPECTED_UNAMBIGUOUS_BUNDLES = 80
EXPECTED_BUNDLE_UNIQUE_SKUS = 120
EXPECTED_BUNDLE_CONFLICT_GROUPS = 40

_XLSX_NS = {
    "m": "http://schemas.openxmlformats.org/spreadsheetml/2006/main",
    "r": "http://schemas.openxmlformats.org/officeDocument/2006/relationships",
    "p": "http://schemas.openxmlformats.org/package/2006/relationships",
}


class ImportDataError(ValueError):
    """The source files are incomplete, inconsistent, or unsafe to import."""


@dataclass(frozen=True)
class ProductCandidate:
    sku: str
    name_zh: str
    name_zh_fallback_to_sku: bool
    name_en: str | None
    product_type: str
    cost_price: Decimal
    cost_price_from_source: bool
    length_mm: Decimal | None
    width_mm: Decimal | None
    height_mm: Decimal | None
    net_weight_g: Decimal | None
    filament_type: str | None
    source_file: str
    source_line: int

    def database_values(self) -> dict[str, Any]:
        return {
            "sku": self.sku,
            "name_zh": self.name_zh,
            "name_en": self.name_en,
            "product_type": self.product_type,
            "cost_price": self.cost_price,
            "length_mm": self.length_mm,
            "width_mm": self.width_mm,
            "height_mm": self.height_mm,
            "net_weight_g": self.net_weight_g,
            "filament_type": self.filament_type,
            "source_channel": "DIANXIAOMI",
        }


@dataclass(frozen=True)
class StockCandidate:
    sku: str
    product_type: str
    total_quantity: int
    reserved_quantity: int
    available_quantity: int
    in_transit_quantity: int | None
    safety_stock_min: int | None
    location_id: None
    source_file: str
    source_line: int


@dataclass
class ImportPlan:
    products: list[ProductCandidate]
    stocks: list[StockCandidate]
    exceptions: list[dict[str, Any]]
    sources: dict[str, dict[str, Any]]
    source_totals: dict[str, dict[str, int | None]]
    accepted_totals: dict[str, int | None]
    counts: dict[str, int]

    def idempotency_keys(self, warehouse_id: int = WAREHOUSE_ID) -> dict[str, list[Any]]:
        """Return the natural keys used by the product and stock upserts."""
        return {
            "products": [product.sku for product in self.products],
            "stocks": [(warehouse_id, stock.sku) for stock in self.stocks],
        }

    def exception_document(self) -> dict[str, Any]:
        return {
            "schema_version": 1,
            "purpose": "Dianxiaomi import exclusions requiring review",
            "source_hashes": {
                label: {
                    "csv_file": Path(metadata["csv"]).name,
                    "csv_sha256": metadata["csv_sha256"],
                    "xlsx_file": Path(metadata["xlsx"]).name,
                    "xlsx_sha256": metadata["xlsx_sha256"],
                    "rows_compared": metadata["csv_rows"],
                    "csv_xlsx_rows_equal": metadata["csv_rows"] == metadata["xlsx_rows"],
                }
                for label, metadata in self.sources.items()
            },
            "counts": {
                "conflicting_bundle_sku_groups": self.counts["conflicting_bundle_sku_groups"],
                "conflicting_bundle_catalog_rows": self.counts["conflicting_bundle_catalog_rows"],
                "bundle_stock_rows_excluded_for_catalog_conflict": self.counts[
                    "bundle_stock_rows_excluded_for_catalog_conflict"
                ],
                "invalid_single_stock_rows": self.counts["invalid_single_stock_rows"],
                "unbalanced_single_stock_rows": self.counts["unbalanced_single_stock_rows"],
                "unbalanced_bundle_stock_rows": self.counts["unbalanced_bundle_stock_rows"],
                "negative_bundle_stock_rows": self.counts["negative_bundle_stock_rows"],
            },
            "exceptions": self.exceptions,
        }

    def summary(self, *, commit_requested: bool = False) -> dict[str, Any]:
        accepted_single = sum(p.product_type == "SINGLE" for p in self.products)
        accepted_bundle = sum(p.product_type == "BUNDLE" for p in self.products)
        accepted_single_stock = sum(s.product_type == "SINGLE" for s in self.stocks)
        accepted_bundle_stock = sum(s.product_type == "BUNDLE" for s in self.stocks)
        return {
            "mode": "commit_requested" if commit_requested else "dry_run",
            "database_connection_attempted": False,
            "database_writes": False,
            "filesystem_writes": False,
            "no_write_guarantee": not commit_requested,
            "warehouse_target": {"id": WAREHOUSE_ID, "code": WAREHOUSE_CODE},
            "mapping": {
                "catalog_key": "Dianxiaomi SKU -> commodity_products.sku",
                "sku_comparison": "case-insensitive diagnostics; stored identifiers retain source casing",
                "catalog_type": "single/bundle file -> commodity_products.product_type",
                "bundle_components": "checked for conflicts; not persisted because no canonical component relation exists",
                "blank_chinese_name": "insert uses SKU fallback; updates preserve existing name_zh",
                "missing_bundle_cost": "insert uses schema zero default; updates preserve existing cost_price",
                "stock_key": "warehouse_id=3 + product_id resolved from stable SKU",
                "stock_quantities": "库存量/占用/可用库存 -> total/reserved/available_quantity",
                "source_warehouse_label": SOURCE_WAREHOUSE_LABEL,
                "source_shelf_value": NO_SHELF_LABEL,
                "source_shelf_mapping": "location_id=NULL; no shelf ID is inferred",
            },
            "source_files": self.sources,
            "catalog": {
                "single_source_rows": self.counts["single_catalog_rows"],
                "single_products_accepted": accepted_single,
                "bundle_source_rows": self.counts["bundle_catalog_rows"],
                "bundle_unique_skus": self.counts["bundle_unique_skus"],
                "bundle_products_accepted": accepted_bundle,
                "bundle_conflict_groups_rejected": self.counts[
                    "conflicting_bundle_sku_groups"
                ],
                "bundle_source_rows_rejected": self.counts[
                    "conflicting_bundle_catalog_rows"
                ],
                "total_products_accepted": len(self.products),
                "name_zh_fallback_to_sku": self.counts["name_zh_fallback_to_sku"],
                "cost_price_missing_from_source": self.counts["cost_price_missing_from_source"],
            },
            "stock": {
                "single_source_rows": self.counts["single_stock_rows"],
                "single_stock_rows_accepted": accepted_single_stock,
                "single_stock_rows_rejected_for_negative_or_unbalanced_values": self.counts[
                    "invalid_single_stock_rows"
                ],
                "bundle_source_rows": self.counts["bundle_stock_rows"],
                "bundle_stock_rows_accepted": accepted_bundle_stock,
                "bundle_stock_rows_rejected_for_catalog_conflict": self.counts[
                    "bundle_stock_rows_excluded_for_catalog_conflict"
                ],
                "bundle_stock_rows_rejected_for_balance": self.counts[
                    "unbalanced_bundle_stock_rows"
                ],
                "accepted_rows": len(self.stocks),
                "source_totals": self.source_totals,
                "accepted_totals": self.accepted_totals,
                "single_source_controls_match": {
                    key: self.source_totals["single"][key]
                    for key in ("total", "available", "reserved")
                }
                == SINGLE_STOCK_CONTROLS,
                "single_controls_scope": "all source single-stock rows before invalid-row exclusions",
                "balance_mismatches": {
                    "single": self.counts["unbalanced_single_stock_rows"],
                    "bundle_source": self.counts["unbalanced_bundle_stock_rows"],
                    "bundle_accepted": 0,
                },
                "in_transit": {
                    "single_source_total": self.source_totals["single"]["in_transit"],
                    "bundle_source_total": None,
                    "bundle_source_rows_without_transit_fields": self.counts[
                        "bundle_stock_rows"
                    ],
                },
            },
            "exception_counts": {
                "conflicting_bundle_sku_groups": self.counts[
                    "conflicting_bundle_sku_groups"
                ],
                "conflicting_bundle_catalog_rows": self.counts[
                    "conflicting_bundle_catalog_rows"
                ],
                "bundle_stock_rows_excluded_for_catalog_conflict": self.counts[
                    "bundle_stock_rows_excluded_for_catalog_conflict"
                ],
                "invalid_single_stock_rows": self.counts["invalid_single_stock_rows"],
                "unbalanced_single_stock_rows": self.counts["unbalanced_single_stock_rows"],
                "negative_bundle_stock_rows": self.counts["negative_bundle_stock_rows"],
                "unbalanced_bundle_stock_rows": self.counts[
                    "unbalanced_bundle_stock_rows"
                ],
                "catalog_products_without_stock": self.counts[
                    "catalog_products_without_stock"
                ],
                "case_normalization_conflict_groups": self.counts[
                    "case_normalization_conflict_groups"
                ],
                "case_normalization_stock_rows_excluded": self.counts[
                    "case_normalization_stock_rows_excluded"
                ],
            },
        }


def _normalize_cell(value: Any) -> str:
    text = "" if value is None else str(value).strip()
    if re.fullmatch(r"-?(?:0|[1-9]\d*)(?:\.\d+)?", text):
        try:
            return format(Decimal(text).normalize(), "f")
        except InvalidOperation:
            pass
    return text


def normalize_sku_code(value: str) -> str:
    """Return a diagnostic key without changing the source SKU kept in records."""
    return value.strip().casefold()


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _column_number(cell_reference: str) -> int:
    column = re.match(r"[A-Z]+", cell_reference)
    if column is None:
        raise ImportDataError("XLSX contains an invalid cell reference")
    number = 0
    for character in column.group(0):
        number = number * 26 + ord(character) - ord("A") + 1
    return number - 1


def _xlsx_rows(path: Path) -> list[list[str]]:
    try:
        with ZipFile(path) as archive:
            names = set(archive.namelist())
            shared_strings: list[str] = []
            if "xl/sharedStrings.xml" in names:
                root = ElementTree.fromstring(archive.read("xl/sharedStrings.xml"))
                shared_strings = [
                    "".join(text.text or "" for text in item.findall(".//m:t", _XLSX_NS))
                    for item in root.findall("m:si", _XLSX_NS)
                ]

            workbook = ElementTree.fromstring(archive.read("xl/workbook.xml"))
            relations = ElementTree.fromstring(archive.read("xl/_rels/workbook.xml.rels"))
            relation_targets = {
                relation.attrib["Id"]: relation.attrib["Target"]
                for relation in relations.findall("p:Relationship", _XLSX_NS)
            }
            sheets = workbook.findall("m:sheets/m:sheet", _XLSX_NS)
            if len(sheets) != 1:
                raise ImportDataError(f"{path.name}: expected one worksheet")
            relation_id = sheets[0].attrib[f"{{{_XLSX_NS['r']}}}id"]
            target = relation_targets[relation_id]
            if target.startswith("/"):
                member = target.lstrip("/")
            elif target.startswith("xl/"):
                member = target
            else:
                member = posixpath.normpath(posixpath.join("xl", target))
            sheet = ElementTree.fromstring(archive.read(member))
            output: list[list[str]] = []
            for row in sheet.findall(".//m:sheetData/m:row", _XLSX_NS):
                values: list[str] = []
                for cell in row.findall("m:c", _XLSX_NS):
                    index = _column_number(cell.attrib["r"])
                    while len(values) <= index:
                        values.append("")
                    cell_type = cell.attrib.get("t")
                    value = cell.find("m:v", _XLSX_NS)
                    if cell_type == "s" and value is not None:
                        content = shared_strings[int(value.text or "0")]
                    elif cell_type == "inlineStr":
                        content = "".join(
                            text.text or "" for text in cell.findall(".//m:t", _XLSX_NS)
                        )
                    else:
                        content = "" if value is None or value.text is None else value.text
                    values[index] = content
                if any(value.strip() for value in values):
                    output.append(values)
            return output
    except (BadZipFile, KeyError, ElementTree.ParseError, OSError, ValueError) as exc:
        if isinstance(exc, ImportDataError):
            raise
        raise ImportDataError(f"Could not read XLSX source {path.name}") from exc


def _xlsx_header_and_rows(path: Path) -> tuple[list[str], list[list[str]]]:
    rows = _xlsx_rows(path)
    if not rows:
        raise ImportDataError(f"{path.name}: worksheet is empty")
    header_index = max(
        range(min(3, len(rows))),
        key=lambda index: len({value.strip() for value in rows[index] if value.strip()}),
    )
    header = rows[header_index]
    if not header or any(not value.strip() for value in header):
        raise ImportDataError(f"{path.name}: blank XLSX header column")
    if len(set(header)) != len(header):
        raise ImportDataError(f"{path.name}: duplicate XLSX header columns")
    data_rows = []
    for row in rows[header_index + 1 :]:
        padded = row[: len(header)] + [""] * max(0, len(header) - len(row))
        if any(value.strip() for value in padded):
            data_rows.append(padded)
    return header, data_rows


def _load_source_pair(label: str, csv_path: Path, xlsx_path: Path | None) -> tuple[list[dict[str, str]], dict[str, Any]]:
    csv_path = csv_path.expanduser().resolve()
    xlsx_path = (xlsx_path or csv_path.with_suffix(".xlsx")).expanduser().resolve()
    if not csv_path.is_file():
        raise ImportDataError(f"{label}: CSV source is missing: {csv_path}")
    if not xlsx_path.is_file():
        raise ImportDataError(f"{label}: XLSX pair is missing: {xlsx_path}")

    try:
        with csv_path.open("r", encoding="utf-8-sig", newline="") as handle:
            reader = csv.DictReader(handle)
            headers = reader.fieldnames or []
            if not headers or any(not header.strip() for header in headers):
                raise ImportDataError(f"{csv_path.name}: CSV header is blank")
            if len(set(headers)) != len(headers):
                raise ImportDataError(f"{csv_path.name}: duplicate CSV header columns")
            rows: list[dict[str, str]] = []
            source_lines: list[int] = []
            for line_number, row in enumerate(reader, start=2):
                if row.get(None):
                    raise ImportDataError(f"{csv_path.name}:{line_number}: extra CSV columns")
                normalized = {header: (row.get(header) or "").strip() for header in headers}
                if any(normalized.values()):
                    rows.append(normalized)
                    source_lines.append(line_number)
    except (OSError, UnicodeDecodeError, csv.Error) as exc:
        raise ImportDataError(f"Could not read CSV source {csv_path.name}") from exc

    xlsx_headers, xlsx_data = _xlsx_header_and_rows(xlsx_path)
    mismatch_rows = 0
    mismatch_cells = 0
    if headers != xlsx_headers:
        raise ImportDataError(f"{label}: CSV/XLSX headers do not match")
    if len(rows) != len(xlsx_data):
        raise ImportDataError(
            f"{label}: CSV/XLSX row counts differ ({len(rows)} vs {len(xlsx_data)})"
        )
    for csv_row, xlsx_row in zip(rows, xlsx_data, strict=True):
        differences = sum(
            _normalize_cell(csv_row[header]) != _normalize_cell(xlsx_row[index])
            for index, header in enumerate(headers)
        )
        if differences:
            mismatch_rows += 1
            mismatch_cells += differences
    if mismatch_rows:
        raise ImportDataError(
            f"{label}: CSV/XLSX content differs in {mismatch_rows} rows / {mismatch_cells} cells"
        )

    for row, line_number in zip(rows, source_lines, strict=True):
        row["__source_line__"] = str(line_number)
    metadata = {
        "csv": str(csv_path),
        "xlsx": str(xlsx_path),
        "csv_sha256": _sha256(csv_path),
        "xlsx_sha256": _sha256(xlsx_path),
        "csv_rows": len(rows),
        "xlsx_rows": len(xlsx_data),
        "headers_equal": True,
        "record_mismatches": mismatch_rows,
        "cell_differences": mismatch_cells,
    }
    return rows, metadata


def _required_text(row: Mapping[str, str], header: str, source: str, line: int) -> str:
    value = (row.get(header) or "").strip()
    if not value:
        raise ImportDataError(f"{source}:{line}: required field {header!r} is blank")
    return value


def _optional_decimal(
    row: Mapping[str, str],
    header: str | None,
    source: str,
    line: int,
    *,
    allow_negative: bool = False,
) -> Decimal | None:
    if header is None:
        return None
    raw = (row.get(header) or "").strip().replace(",", "")
    if not raw:
        return None
    try:
        value = Decimal(raw)
    except InvalidOperation as exc:
        raise ImportDataError(f"{source}:{line}: invalid numeric field {header!r}") from exc
    if not value.is_finite() or (value < 0 and not allow_negative):
        raise ImportDataError(f"{source}:{line}: negative or non-finite field {header!r}")
    return value


def _required_decimal(row: Mapping[str, str], header: str, source: str, line: int) -> Decimal:
    value = _optional_decimal(row, header, source, line)
    if value is None:
        raise ImportDataError(f"{source}:{line}: required numeric field {header!r} is blank")
    return value


def _optional_int(
    row: Mapping[str, str],
    header: str | None,
    source: str,
    line: int,
    *,
    allow_negative: bool = False,
) -> int | None:
    value = _optional_decimal(row, header, source, line, allow_negative=allow_negative)
    if value is None:
        return None
    if value != value.to_integral_value():
        raise ImportDataError(f"{source}:{line}: field {header!r} must be an integer")
    return int(value)


def _required_int(row: Mapping[str, str], header: str, source: str, line: int) -> int:
    value = _optional_int(row, header, source, line)
    if value is None:
        raise ImportDataError(f"{source}:{line}: required integer field {header!r} is blank")
    return value


def _pick_header(headers: Iterable[str], *candidates: str, required: bool = True) -> str | None:
    available = set(headers)
    for candidate in candidates:
        if candidate in available:
            return candidate
    if required:
        raise ImportDataError(f"Source is missing a required column: {' / '.join(candidates)}")
    return None


def _candidate_from_catalog(
    row: Mapping[str, str], headers: Sequence[str], product_type: str, source: str
) -> tuple[ProductCandidate, str | None, Decimal | None, dict[str, Any]]:
    line = int(row["__source_line__"])
    sku_header = "sku(必填)" if product_type == "SINGLE" else "SKU"
    sku = _required_text(row, sku_header, source, line)
    source_name_zh = (row.get("中文名称") or "").strip()
    name_zh_fallback_to_sku = not bool(source_name_zh)
    name_zh = source_name_zh or sku
    english_header = _pick_header(headers, "英文名称", required=False)
    price_header = _pick_header(
        headers, "采购参考价（RMB）", "采购参考价", required=False
    )
    cost = (
        _required_decimal(row, price_header, source, line)
        if price_header is not None
        else Decimal("0")
    )

    def dimension(name: str) -> Decimal | None:
        header = _pick_header(headers, name, required=False)
        value = _optional_decimal(row, header, source, line)
        return None if value is None else value * Decimal("10")

    weight_header = _pick_header(headers, "商品净重（g）", required=False)
    material_header = _pick_header(headers, "材质", required=False)
    product = ProductCandidate(
        sku=sku,
        name_zh=name_zh,
        name_zh_fallback_to_sku=name_zh_fallback_to_sku,
        name_en=((row.get(english_header) or "").strip() or None) if english_header else None,
        product_type=product_type,
        cost_price=cost,
        cost_price_from_source=price_header is not None,
        length_mm=dimension("长(cm)"),
        width_mm=dimension("宽(cm)"),
        height_mm=dimension("高(cm)"),
        net_weight_g=_optional_decimal(row, weight_header, source, line),
        filament_type=((row.get(material_header) or "").strip() or None) if material_header else None,
        source_file=source,
        source_line=line,
    )
    for value, limit, field in (
        (product.sku, 128, "SKU"),
        (product.name_zh, 255, "中文名称"),
        (product.name_en, 255, "英文名称"),
        (product.filament_type, 128, "材质"),
    ):
        if value is not None and len(value) > limit:
            raise ImportDataError(f"{source}:{line}: {field} exceeds target column length {limit}")

    component_text: str | None = None
    quantity: Decimal | None = None
    if product_type == "BUNDLE":
        component_header = _pick_header(headers, "包含的商品SKU")
        quantity_header = _pick_header(headers, "数量")
        component_text = (row.get(component_header) or "").strip()
        quantity = _optional_decimal(row, quantity_header, source, line)
    fingerprint = {
        "name_zh": product.name_zh,
        "name_en": product.name_en,
        "cost_price": str(product.cost_price.normalize()),
        "length_mm": None if product.length_mm is None else str(product.length_mm.normalize()),
        "width_mm": None if product.width_mm is None else str(product.width_mm.normalize()),
        "height_mm": None if product.height_mm is None else str(product.height_mm.normalize()),
        "net_weight_g": None if product.net_weight_g is None else str(product.net_weight_g.normalize()),
        "filament_type": product.filament_type,
    }
    return product, component_text, quantity, fingerprint


def _build_catalog(
    rows: Sequence[dict[str, str]], headers: Sequence[str], product_type: str, source: str
) -> tuple[list[ProductCandidate], set[str], list[dict[str, Any]], int, int]:
    grouped: dict[str, list[tuple[ProductCandidate, str | None, Decimal | None, dict[str, Any]]]] = defaultdict(list)
    for row in rows:
        product, components, quantity, fingerprint = _candidate_from_catalog(
            row, headers, product_type, source
        )
        grouped[normalize_sku_code(product.sku)].append((product, components, quantity, fingerprint))

    accepted: list[ProductCandidate] = []
    conflicts: list[dict[str, Any]] = []
    conflict_skus: set[str] = set()
    rejected_rows = 0
    if product_type == "SINGLE":
        duplicates = []
        for normalized_sku, entries in grouped.items():
            if len(entries) <= 1:
                continue
            source_skus = sorted({entry[0].sku for entry in entries})
            if len(source_skus) == 1:
                duplicates.append(source_skus[0])
                continue
            conflict_skus.add(normalized_sku)
            rejected_rows += len(entries)
            conflicts.append(
                {
                    "type": "sku_normalization_conflict",
                    "product_type": product_type,
                    "sku_codes": source_skus,
                    "reason_codes": ["case_insensitive_catalog_sku_collision"],
                    "source_file": source,
                    "rows": [
                        {"sku": entry[0].sku, "csv_line": entry[0].source_line}
                        for entry in entries
                    ],
                }
            )
        if duplicates:
            raise ImportDataError(
                f"{source}: {len(duplicates)} duplicate single SKU groups; refusing import"
            )
        accepted = [entries[0][0] for entries in grouped.values() if len(entries) == 1]
        return accepted, conflict_skus, conflicts, rejected_rows, len(grouped)

    for normalized_sku, entries in grouped.items():
        sku = entries[0][0].sku
        source_skus = sorted({entry[0].sku for entry in entries})
        canonical_fields = {json.dumps(entry[3], sort_keys=True, ensure_ascii=False) for entry in entries}
        compositions = {(entry[1], entry[2]) for entry in entries}
        reasons: list[str] = []
        if len(source_skus) > 1:
            reasons.append("case_insensitive_catalog_sku_collision")
        if len(canonical_fields) > 1:
            reasons.append("conflicting_product_fields")
        if any(not components or quantity is None for _, components, quantity, _ in entries):
            reasons.append("missing_bundle_components_or_quantity")
        if len(compositions) > 1:
            reasons.append("conflicting_component_list_or_quantity")
        if reasons:
            conflict_skus.add(normalized_sku)
            rejected_rows += len(entries)
            conflicts.append(
                {
                    "type": (
                        "sku_normalization_conflict"
                        if len(source_skus) > 1
                        else "bundle_catalog_conflict"
                    ),
                    "product_type": product_type,
                    "sku": sku,
                    "sku_codes": source_skus,
                    "reason_codes": reasons,
                    "source_file": source,
                    "rows": [
                        {
                            "csv_line": entry[0].source_line,
                            "component_skus": entry[1],
                            "quantity": None if entry[2] is None else str(entry[2]),
                        }
                        for entry in entries
                    ],
                }
            )
            continue
        accepted.append(entries[0][0])
    return accepted, conflict_skus, conflicts, rejected_rows, len(grouped)


def _stock_candidate(
    row: Mapping[str, str], headers: Sequence[str], product_type: str, source: str
) -> StockCandidate:
    line = int(row["__source_line__"])
    sku = _required_text(row, "SKU", source, line)
    warehouse = _required_text(row, "仓库", source, line)
    if warehouse != SOURCE_WAREHOUSE_LABEL:
        raise ImportDataError(
            f"{source}:{line}: unexpected warehouse label; expected {SOURCE_WAREHOUSE_LABEL}"
        )
    shelf = (row.get("货架位") or "").strip()
    if shelf not in {"", NO_SHELF_LABEL}:
        raise ImportDataError(f"{source}:{line}: shelf value has no explicit canonical location mapping")

    total = _optional_int(row, "库存量", source, line, allow_negative=True)
    reserved = _optional_int(row, "占用", source, line, allow_negative=True)
    available = _optional_int(row, "可用库存", source, line, allow_negative=True)
    if total is None or reserved is None or available is None:
        raise ImportDataError(f"{source}:{line}: stock total/reserved/available must be explicit")
    transit_columns = ("采购在途", "库内在途", "调拨在途")
    present_transit_columns = [column for column in transit_columns if column in headers]
    transit: int | None = None
    if len(present_transit_columns) == len(transit_columns):
        transit_values = [
            _optional_int(row, column, source, line, allow_negative=True)
            for column in transit_columns
        ]
        if all(value is not None for value in transit_values):
            transit = sum(value or 0 for value in transit_values)
    safety_header = _pick_header(headers, "安全库存量", required=False)
    safety = _optional_int(row, safety_header, source, line, allow_negative=True)
    return StockCandidate(
        sku=sku,
        product_type=product_type,
        total_quantity=total,
        reserved_quantity=reserved,
        available_quantity=available,
        in_transit_quantity=transit,
        safety_stock_min=safety,
        location_id=None,
        source_file=source,
        source_line=line,
    )


def _add_totals(stocks: Iterable[StockCandidate]) -> dict[str, int | None]:
    rows = list(stocks)
    transit_values = [stock.in_transit_quantity for stock in rows]
    return {
        "total": sum(stock.total_quantity for stock in rows),
        "reserved": sum(stock.reserved_quantity for stock in rows),
        "available": sum(stock.available_quantity for stock in rows),
        "in_transit": (
            sum(value for value in transit_values if value is not None)
            if all(value is not None for value in transit_values)
            else None
        ),
    }


def _negative_stock_fields(stock: StockCandidate) -> list[str]:
    values = {
        "total_quantity": stock.total_quantity,
        "reserved_quantity": stock.reserved_quantity,
        "available_quantity": stock.available_quantity,
        "in_transit_quantity": stock.in_transit_quantity,
        "safety_stock_min": stock.safety_stock_min,
    }
    return [name for name, value in values.items() if value is not None and value < 0]


def build_import_plan(
    *,
    single_catalog_csv: Path,
    bundle_catalog_csv: Path,
    single_stock_csv: Path,
    bundle_stock_csv: Path,
    single_catalog_xlsx: Path | None = None,
    bundle_catalog_xlsx: Path | None = None,
    single_stock_xlsx: Path | None = None,
    bundle_stock_xlsx: Path | None = None,
    enforce_production_counts: bool = True,
) -> ImportPlan:
    """Read and validate source pairs into a deterministic, DB-free import plan."""
    pair_args = {
        "single_catalog": (single_catalog_csv, single_catalog_xlsx),
        "bundle_catalog": (bundle_catalog_csv, bundle_catalog_xlsx),
        "single_stock": (single_stock_csv, single_stock_xlsx),
        "bundle_stock": (bundle_stock_csv, bundle_stock_xlsx),
    }
    loaded: dict[str, tuple[list[dict[str, str]], dict[str, Any]]] = {}
    for label, (csv_path, xlsx_path) in pair_args.items():
        loaded[label] = _load_source_pair(label, Path(csv_path), None if xlsx_path is None else Path(xlsx_path))
    source_metadata = {label: metadata for label, (_, metadata) in loaded.items()}
    single_rows, single_meta = loaded["single_catalog"]
    bundle_rows, bundle_meta = loaded["bundle_catalog"]
    single_headers = [header for header in single_rows[0] if header != "__source_line__"] if single_rows else []
    bundle_headers = [header for header in bundle_rows[0] if header != "__source_line__"] if bundle_rows else []
    single_products, single_conflict_skus, single_conflicts, rejected_single_rows, _ = _build_catalog(
        single_rows, single_headers, "SINGLE", Path(single_meta["csv"]).name
    )
    bundle_products, conflict_skus, bundle_conflicts, rejected_bundle_rows, bundle_unique = _build_catalog(
        bundle_rows, bundle_headers, "BUNDLE", Path(bundle_meta["csv"]).name
    )
    if len(single_products) + rejected_single_rows != len(single_rows):
        raise ImportDataError("Single catalog has nonunique SKUs")
    if enforce_production_counts:
        if len(single_products) != EXPECTED_SINGLE_PRODUCTS:
            raise ImportDataError(
                f"Expected {EXPECTED_SINGLE_PRODUCTS} unique single SKUs, found {len(single_products)}"
            )
        if len(bundle_products) != EXPECTED_UNAMBIGUOUS_BUNDLES:
            raise ImportDataError(
                f"Expected {EXPECTED_UNAMBIGUOUS_BUNDLES} unambiguous bundles, found {len(bundle_products)}"
            )

    singles, single_stock_meta = loaded["single_stock"]
    bundles, bundle_stock_meta = loaded["bundle_stock"]
    single_stock_headers = [header for header in singles[0] if header != "__source_line__"] if singles else []
    bundle_stock_headers = [header for header in bundles[0] if header != "__source_line__"] if bundles else []
    single_stock: list[StockCandidate] = []
    single_stock_source: list[StockCandidate] = []
    bundle_stock: list[StockCandidate] = []
    single_skus = {normalize_sku_code(product.sku) for product in single_products}
    bundle_skus = {normalize_sku_code(product.sku) for product in bundle_products}
    all_bundle_catalog_skus = {normalize_sku_code(row["SKU"]) for row in bundle_rows}
    all_single_catalog_skus = single_skus | single_conflict_skus
    all_catalog_skus = all_single_catalog_skus | all_bundle_catalog_skus
    single_conflicts = [*single_conflicts, *bundle_conflicts]
    exceptions: list[dict[str, Any]] = []
    if all_single_catalog_skus & all_bundle_catalog_skus:
        raise ImportDataError("Single and bundle catalogs share a case-insensitive SKU")
    if enforce_production_counts and bundle_unique != EXPECTED_BUNDLE_UNIQUE_SKUS:
        raise ImportDataError(
            f"Expected {EXPECTED_BUNDLE_UNIQUE_SKUS} distinct bundle SKUs, found {bundle_unique}"
        )
    if enforce_production_counts and len(conflict_skus) != EXPECTED_BUNDLE_CONFLICT_GROUPS:
        raise ImportDataError(
            f"Expected {EXPECTED_BUNDLE_CONFLICT_GROUPS} conflicting bundle groups, found {len(conflict_skus)}"
        )

    seen_single: dict[str, str] = {}
    single_products_by_key = {
        normalize_sku_code(product.sku): product for product in single_products
    }
    invalid_single_stock_rows = 0
    unbalanced_single_stock_rows = 0
    stock_normalization_conflicts = 0
    for row in singles:
        stock = _stock_candidate(row, single_stock_headers, "SINGLE", Path(single_stock_meta["csv"]).name)
        normalized_sku = normalize_sku_code(stock.sku)
        if normalized_sku in seen_single:
            previous_sku = seen_single[normalized_sku]
            conflict_type = "case-insensitive" if previous_sku != stock.sku else "exact"
            raise ImportDataError(
                f"{stock.source_file}:{stock.source_line}: duplicate {conflict_type} single stock SKU"
            )
        seen_single[normalized_sku] = stock.sku
        if normalized_sku in single_conflict_skus:
            single_stock_source.append(stock)
            stock_normalization_conflicts += 1
            exceptions.append(
                {
                    "type": "sku_normalization_conflict",
                    "sku": stock.sku,
                    "reason_codes": ["catalog_sku_case_collision"],
                    "source_file": stock.source_file,
                    "csv_line": stock.source_line,
                }
            )
            continue
        if normalized_sku not in all_single_catalog_skus:
            raise ImportDataError(f"{stock.source_file}:{stock.source_line}: stock SKU is absent from the single catalog")
        catalog_product = single_products_by_key.get(normalized_sku)
        if catalog_product is None:
            continue
        single_stock_source.append(stock)
        if stock.sku != catalog_product.sku:
            stock_normalization_conflicts += 1
            exceptions.append(
                {
                    "type": "sku_normalization_conflict",
                    "sku": stock.sku,
                    "catalog_sku": catalog_product.sku,
                    "reason_codes": ["stock_catalog_case_mismatch"],
                    "source_file": stock.source_file,
                    "csv_line": stock.source_line,
                }
            )
            continue
        negative_fields = _negative_stock_fields(stock)
        balanced = stock.total_quantity == stock.available_quantity + stock.reserved_quantity
        reasons = []
        if negative_fields:
            reasons.append("negative_stock_quantity_not_allowed_by_target_schema")
        if not balanced:
            reasons.append("total_does_not_equal_available_plus_reserved")
            unbalanced_single_stock_rows += 1
        if reasons:
            invalid_single_stock_rows += 1
            exceptions.append(
                {
                    "type": "invalid_single_stock",
                    "sku": stock.sku,
                    "reason_codes": reasons,
                    "negative_fields": negative_fields,
                    "source_file": stock.source_file,
                    "csv_line": stock.source_line,
                    "total_quantity": stock.total_quantity,
                    "available_quantity": stock.available_quantity,
                    "reserved_quantity": stock.reserved_quantity,
                }
            )
            continue
        single_stock.append(stock)

    single_totals = _add_totals(single_stock_source)
    if enforce_production_counts and {
        "total": single_totals["total"],
        "available": single_totals["available"],
        "reserved": single_totals["reserved"],
    } != SINGLE_STOCK_CONTROLS:
        raise ImportDataError(
            "Single-stock aggregate controls do not match 2095 total / 1975 available / 120 reserved"
        )

    seen_bundle: dict[str, str] = {}
    conflicting_bundle_stock_rows = 0
    unbalanced_bundle_stock_rows = 0
    negative_bundle_stock_rows = 0
    bundle_stock_source: list[StockCandidate] = []
    bundle_products_by_key = {
        normalize_sku_code(product.sku): product for product in bundle_products
    }
    for row in bundles:
        stock = _stock_candidate(row, bundle_stock_headers, "BUNDLE", Path(bundle_stock_meta["csv"]).name)
        normalized_sku = normalize_sku_code(stock.sku)
        if normalized_sku in seen_bundle:
            previous_sku = seen_bundle[normalized_sku]
            conflict_type = "case-insensitive" if previous_sku != stock.sku else "exact"
            raise ImportDataError(
                f"{stock.source_file}:{stock.source_line}: duplicate {conflict_type} bundle stock SKU"
            )
        seen_bundle[normalized_sku] = stock.sku
        if normalized_sku not in all_catalog_skus:
            raise ImportDataError(f"{stock.source_file}:{stock.source_line}: stock SKU is absent from both catalogs")
        if normalized_sku not in bundle_skus and normalized_sku not in conflict_skus:
            raise ImportDataError(f"{stock.source_file}:{stock.source_line}: bundle stock SKU is absent from the bundle catalog")
        bundle_stock_source.append(stock)
        if normalized_sku in conflict_skus:
            conflicting_bundle_stock_rows += 1
            exceptions.append(
                {
                    "type": "bundle_stock_excluded_for_catalog_conflict",
                    "sku": stock.sku,
                    "reason_codes": ["bundle_catalog_components_or_fields_conflict"],
                    "source_file": stock.source_file,
                    "csv_line": stock.source_line,
                }
            )
        elif normalized_sku in bundle_products_by_key and stock.sku != bundle_products_by_key[normalized_sku].sku:
            stock_normalization_conflicts += 1
            exceptions.append(
                {
                    "type": "sku_normalization_conflict",
                    "sku": stock.sku,
                    "catalog_sku": bundle_products_by_key[normalized_sku].sku,
                    "reason_codes": ["stock_catalog_case_mismatch"],
                    "source_file": stock.source_file,
                    "csv_line": stock.source_line,
                }
            )
        balanced = stock.total_quantity == stock.available_quantity + stock.reserved_quantity
        negative_fields = _negative_stock_fields(stock)
        if not balanced or negative_fields:
            reason_codes = []
            if not balanced:
                reason_codes.append("total_does_not_equal_available_plus_reserved")
                unbalanced_bundle_stock_rows += 1
            if negative_fields:
                reason_codes.append("negative_stock_quantity_not_allowed_by_target_schema")
                negative_bundle_stock_rows += 1
            exception_type = "unbalanced_bundle_stock" if not balanced else "negative_bundle_stock"
            exception = {
                "type": exception_type,
                "sku": stock.sku,
                "reason_codes": reason_codes,
                "negative_fields": negative_fields,
                "source_file": stock.source_file,
                "csv_line": stock.source_line,
                "total_quantity": stock.total_quantity,
                "available_quantity": stock.available_quantity,
                "reserved_quantity": stock.reserved_quantity,
            }
            if not balanced:
                exception["balance_delta_total_minus_available_and_reserved"] = (
                    stock.total_quantity - stock.available_quantity - stock.reserved_quantity
                )
            exceptions.append(exception)
            continue
        if normalized_sku in bundle_skus and stock.sku == bundle_products_by_key[normalized_sku].sku:
            bundle_stock.append(stock)

    products = [*single_products, *bundle_products]
    stocks = [*single_stock, *bundle_stock]
    accepted_totals = _add_totals(stocks)
    source_totals = {
        "single": single_totals,
        "bundle": _add_totals(bundle_stock_source),
        "combined": _add_totals([*single_stock_source, *bundle_stock_source]),
    }
    products_with_stock = {normalize_sku_code(stock.sku) for stock in stocks}
    counts = {
        "single_catalog_rows": len(single_rows),
        "single_products_accepted": len(single_products),
        "bundle_catalog_rows": len(bundle_rows),
        "bundle_unique_skus": bundle_unique,
        "bundle_products_accepted": len(bundle_products),
        "conflicting_bundle_sku_groups": len(conflict_skus),
        "conflicting_bundle_catalog_rows": rejected_bundle_rows,
        "case_normalization_conflict_groups": sum(
            item["type"] == "sku_normalization_conflict" for item in single_conflicts
        ),
        "case_normalization_stock_rows_excluded": stock_normalization_conflicts,
        "single_stock_rows": len(single_stock_source),
        "single_stock_rows_accepted": len(single_stock),
        "invalid_single_stock_rows": invalid_single_stock_rows,
        "unbalanced_single_stock_rows": unbalanced_single_stock_rows,
        "bundle_stock_rows": len(bundle_stock_source),
        "bundle_stock_rows_excluded_for_catalog_conflict": conflicting_bundle_stock_rows,
        "unbalanced_bundle_stock_rows": unbalanced_bundle_stock_rows,
        "negative_bundle_stock_rows": negative_bundle_stock_rows,
        "catalog_products_without_stock": len(all_catalog_skus - products_with_stock),
        "name_zh_fallback_to_sku": sum(
            product.name_zh_fallback_to_sku for product in products
        ),
        "cost_price_missing_from_source": sum(
            not product.cost_price_from_source for product in products
        ),
    }
    return ImportPlan(
        products=products,
        stocks=stocks,
        exceptions=[*single_conflicts, *exceptions],
        sources=source_metadata,
        source_totals=source_totals,
        accepted_totals=accepted_totals,
        counts=counts,
    )


def product_upsert_values(product: ProductCandidate) -> tuple[dict[str, Any], dict[str, Any]]:
    values = product.database_values()
    update_values = {
        name: values[name]
        for name in (
            "name_zh",
            "name_en",
            "product_type",
            "cost_price",
            "length_mm",
            "width_mm",
            "height_mm",
            "net_weight_g",
            "filament_type",
        )
    }
    if product.name_zh_fallback_to_sku:
        update_values.pop("name_zh", None)
    if not product.cost_price_from_source:
        update_values.pop("cost_price", None)
    for optional_field in (
        "name_en",
        "length_mm",
        "width_mm",
        "height_mm",
        "net_weight_g",
        "filament_type",
    ):
        if values[optional_field] is None:
            update_values.pop(optional_field, None)
    return values, update_values


def database_import_preview(db: Any, plan: ImportPlan) -> dict[str, Any]:
    """Return the exact additive changes and conflicts without mutating the database."""
    from sqlalchemy import select

    from app.db.models import CommodityProduct, InventoryStock, Warehouse

    warehouse = db.scalar(select(Warehouse).where(Warehouse.id == WAREHOUSE_ID))
    if warehouse is None or warehouse.code != WAREHOUSE_CODE:
        raise ImportDataError(
            f"Refusing database reconciliation: warehouse id {WAREHOUSE_ID} is not code {WAREHOUSE_CODE}"
        )

    existing_products = list(db.scalars(select(CommodityProduct)))
    products_by_key: dict[str, list[CommodityProduct]] = defaultdict(list)
    for product in existing_products:
        products_by_key[normalize_sku_code(product.sku)].append(product)

    existing_stock_rows = list(
        db.execute(
            select(InventoryStock, CommodityProduct.sku)
            .join(CommodityProduct, CommodityProduct.id == InventoryStock.product_id)
            .where(InventoryStock.warehouse_id == WAREHOUSE_ID)
        )
    )
    stocks_by_product_id = {stock.product_id: stock for stock, _ in existing_stock_rows}
    source_products = {
        normalize_sku_code(product.sku): product for product in plan.products
    }
    source_stocks = {
        normalize_sku_code(stock.sku): stock for stock in plan.stocks
    }
    source_catalog_keys = set(source_products)
    for exception in plan.exceptions:
        if exception.get("source_file") and not exception.get("csv_line"):
            if exception.get("sku"):
                source_catalog_keys.add(normalize_sku_code(str(exception["sku"])))
            for source_row in exception.get("rows", []):
                if source_row.get("sku"):
                    source_catalog_keys.add(normalize_sku_code(str(source_row["sku"])))
    source_stock_keys = set(source_stocks)
    for exception in plan.exceptions:
        if exception.get("csv_line") and exception.get("sku"):
            source_stock_keys.add(normalize_sku_code(str(exception["sku"])))

    actions: list[dict[str, Any]] = []
    conflicts: list[dict[str, Any]] = []
    rows: list[dict[str, Any]] = []

    for normalized_sku, product in source_products.items():
        matches = products_by_key.get(normalized_sku, [])
        if len(matches) > 1 or (matches and matches[0].sku != product.sku):
            stored_codes = [item.sku for item in matches]
            conflict = {
                "type": "sku_normalization_conflict",
                "sku": product.sku,
                "stored_skus": stored_codes,
                "source_file": product.source_file,
                "source_line": product.source_line,
            }
            conflicts.append(conflict)
            rows.append({"record_type": "catalog", **conflict, "status": "code_normalization_conflict"})
            continue
        if not matches:
            action = {
                "action": "insert_catalog",
                "sku": product.sku,
                "product_type": product.product_type,
                "source_file": product.source_file,
                "source_line": product.source_line,
            }
            actions.append(action)
            rows.append({"record_type": "catalog", **action, "status": "catalog_missing"})
            continue
        existing = matches[0]
        if existing.product_type != product.product_type:
            conflict = {
                "type": "catalog_type_conflict",
                "sku": product.sku,
                "source_product_type": product.product_type,
                "erp_product_type": existing.product_type,
                "source_file": product.source_file,
                "source_line": product.source_line,
            }
            conflicts.append(conflict)
            rows.append({"record_type": "catalog", **conflict, "status": "catalog_type_conflict"})
            continue
        rows.append(
            {
                "record_type": "catalog",
                "sku": product.sku,
                "erp_sku": existing.sku,
                "status": "catalog_present",
            }
        )

    for normalized_sku, stock in source_stocks.items():
        product = source_products.get(normalized_sku)
        matching_products = products_by_key.get(normalized_sku, [])
        source_values = {
            "total": stock.total_quantity,
            "reserved": stock.reserved_quantity,
            "available": stock.available_quantity,
        }
        if stock.in_transit_quantity is not None:
            source_values["in_transit"] = stock.in_transit_quantity
        if stock.safety_stock_min is not None:
            source_values["safety_stock_min"] = stock.safety_stock_min
        if product is None:
            conflict = {
                "type": "source_stock_without_accepted_catalog",
                "sku": stock.sku,
                "source_file": stock.source_file,
                "source_line": stock.source_line,
            }
            conflicts.append(conflict)
            rows.append({"record_type": "stock", **conflict, "source": source_values, "status": "catalog_conflict"})
            continue
        if len(matching_products) > 1 or (matching_products and matching_products[0].sku != product.sku):
            conflict = {
                "type": "sku_normalization_conflict",
                "sku": stock.sku,
                "stored_skus": [item.sku for item in matching_products],
                "source_file": stock.source_file,
                "source_line": stock.source_line,
            }
            conflicts.append(conflict)
            rows.append({"record_type": "stock", **conflict, "source": source_values, "status": "code_normalization_conflict"})
            continue
        existing_product = matching_products[0] if matching_products else None
        if existing_product is not None:
            existing_stock = stocks_by_product_id.get(existing_product.id)
        else:
            existing_stock = None

        if existing_stock is None:
            status = "missing_stock_source_zero" if stock.total_quantity == 0 else "missing_stock"
            action = {
                "action": "insert_stock",
                "sku": stock.sku,
                **source_values,
                "source_file": stock.source_file,
                "source_line": stock.source_line,
            }
            actions.append(action)
            rows.append({"record_type": "stock", **action, "status": status})
            continue

        erp_values = {
            "total": existing_stock.total_quantity,
            "reserved": existing_stock.reserved_quantity,
            "available": existing_stock.available_quantity,
        }
        if stock.in_transit_quantity is not None:
            erp_values["in_transit"] = existing_stock.in_transit_quantity
        if stock.safety_stock_min is not None:
            erp_values["safety_stock_min"] = existing_stock.safety_stock_min
        if source_values != erp_values:
            conflict = {
                "type": "stock_quantity_conflict",
                "sku": stock.sku,
                "source": source_values,
                "erp": erp_values,
                "source_file": stock.source_file,
                "source_line": stock.source_line,
            }
            conflicts.append(conflict)
            rows.append({"record_type": "stock", **conflict, "status": "stock_quantity_conflict"})
        else:
            status = "stock_zero" if stock.total_quantity == 0 else "stock_present"
            rows.append(
                {
                    "record_type": "stock",
                    "sku": stock.sku,
                    "source": source_values,
                    "erp": erp_values,
                    "status": status,
                }
            )

    for product in existing_products:
        normalized_sku = normalize_sku_code(product.sku)
        if normalized_sku not in source_catalog_keys:
            rows.append(
                {
                    "record_type": "catalog",
                    "sku": product.sku,
                    "status": "missing_catalog_in_source",
                }
            )
    for stock, sku in existing_stock_rows:
        normalized_sku = normalize_sku_code(sku)
        if normalized_sku not in source_stock_keys:
            rows.append(
                {
                    "record_type": "stock",
                    "sku": sku,
                    "erp": {
                        "total": stock.total_quantity,
                        "reserved": stock.reserved_quantity,
                        "available": stock.available_quantity,
                    },
                    "status": "missing_stock_in_source",
                }
            )

    digest_payload = {
        "warehouse_id": WAREHOUSE_ID,
        "warehouse_code": WAREHOUSE_CODE,
        "source_hashes": {
            label: {
                "csv_sha256": metadata["csv_sha256"],
                "xlsx_sha256": metadata["xlsx_sha256"],
            }
            for label, metadata in sorted(plan.sources.items())
        },
        "actions": actions,
        "conflicts": conflicts,
    }
    review_hash = hashlib.sha256(
        json.dumps(digest_payload, ensure_ascii=False, sort_keys=True, default=str).encode("utf-8")
    ).hexdigest()
    return {
        "warehouse": {"id": warehouse.id, "code": warehouse.code},
        "rows": rows,
        "actions": actions,
        "conflicts": conflicts,
        "review_hash": review_hash,
        "counts": {
            "catalog_missing": sum(row.get("status") == "catalog_missing" for row in rows),
            "catalog_present": sum(row.get("status") == "catalog_present" for row in rows),
            "stock_missing": sum(row.get("status") in {"missing_stock", "missing_stock_source_zero"} for row in rows),
            "stock_zero": sum(row.get("status") == "stock_zero" for row in rows),
            "stock_quantity_conflict": sum(row.get("status") == "stock_quantity_conflict" for row in rows),
            "code_normalization_conflict": sum(row.get("status") == "code_normalization_conflict" for row in rows),
        },
    }


def _commit_plan(plan: ImportPlan, *, expected_review_hash: str) -> dict[str, Any]:
    """Insert only missing, reviewed rows in one atomic PostgreSQL transaction."""
    from sqlalchemy import select, text
    from sqlalchemy.dialects.postgresql import insert as pg_insert

    from app.db.models import CommodityProduct, InventoryStock
    from app.db.session import get_session_factory

    factory = get_session_factory()
    with factory.begin() as db:
        if db.bind is not None and db.bind.dialect.name == "postgresql":
            db.execute(text("LOCK TABLE commodity_products IN SHARE ROW EXCLUSIVE MODE"))
            db.execute(text("LOCK TABLE inventory_stocks IN SHARE ROW EXCLUSIVE MODE"))
        preview = database_import_preview(db, plan)
        if preview["conflicts"]:
            raise ImportDataError(
                f"Refusing commit: database preview has {len(preview['conflicts'])} unresolved conflicts"
            )
        if preview["review_hash"] != expected_review_hash:
            raise ImportDataError("Refusing commit: database changes differ from the reviewed preview hash")

        products_by_sku = {product.sku: product for product in plan.products}
        missing_product_skus = [
            action["sku"] for action in preview["actions"] if action["action"] == "insert_catalog"
        ]
        for sku in missing_product_skus:
            values, _ = product_upsert_values(products_by_sku[sku])
            statement = pg_insert(CommodityProduct).values(**values).on_conflict_do_nothing(
                index_elements=[CommodityProduct.sku]
            )
            db.execute(statement)

        sku_values = [product.sku for product in plan.products]
        product_ids = dict(
            db.execute(
                select(CommodityProduct.sku, CommodityProduct.id).where(
                    CommodityProduct.sku.in_(sku_values)
                )
            ).all()
        )
        if len(product_ids) != len(plan.products):
            raise ImportDataError("Refusing commit: not all exact source SKUs resolved after insert")

        stock_by_sku = {stock.sku: stock for stock in plan.stocks}
        missing_stock_skus = [
            action["sku"] for action in preview["actions"] if action["action"] == "insert_stock"
        ]
        for sku in missing_stock_skus:
            stock = stock_by_sku[sku]
            values, _ = stock_upsert_values(
                stock, product_id=product_ids[sku], warehouse_id=WAREHOUSE_ID
            )
            statement = pg_insert(InventoryStock).values(**values).on_conflict_do_nothing(
                index_elements=[InventoryStock.warehouse_id, InventoryStock.product_id]
            )
            db.execute(statement)

        db.flush()
        for sku in missing_stock_skus:
            stock = stock_by_sku[sku]
            saved = db.scalar(
                select(InventoryStock).where(
                    InventoryStock.warehouse_id == WAREHOUSE_ID,
                    InventoryStock.product_id == product_ids[sku],
                )
            )
            if saved is None or (
                saved.total_quantity,
                saved.reserved_quantity,
                saved.available_quantity,
            ) != (stock.total_quantity, stock.reserved_quantity, stock.available_quantity):
                raise ImportDataError(f"Refusing commit: post-insert verification failed for SKU {sku}")
    return {
        "catalog_rows_inserted": len(missing_product_skus),
        "stock_rows_inserted": len(missing_stock_skus),
        "updated_existing_rows": 0,
        "transaction": "committed_atomically",
    }


def stock_upsert_values(
    stock: StockCandidate, *, product_id: int, warehouse_id: int = WAREHOUSE_ID
) -> tuple[dict[str, Any], dict[str, Any]]:
    """Build insert/update values without replacing source-absent stock fields."""
    values: dict[str, Any] = {
        "warehouse_id": warehouse_id,
        "product_id": product_id,
        "total_quantity": stock.total_quantity,
        "reserved_quantity": stock.reserved_quantity,
        "available_quantity": stock.available_quantity,
        "location_id": stock.location_id,
    }
    update_values = {
        name: values[name]
        for name in (
            "total_quantity",
            "reserved_quantity",
            "available_quantity",
            "location_id",
        )
    }
    if stock.in_transit_quantity is not None:
        values["in_transit_quantity"] = stock.in_transit_quantity
        update_values["in_transit_quantity"] = stock.in_transit_quantity
    if stock.safety_stock_min is not None:
        values["safety_stock_min"] = stock.safety_stock_min
        update_values["safety_stock_min"] = stock.safety_stock_min
    return values, update_values


def _parse_aware_timestamp(value: str, label: str) -> datetime:
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError as exc:
        raise ImportDataError(f"{label} must be an ISO-8601 timestamp with a timezone") from exc
    if parsed.tzinfo is None or parsed.utcoffset() is None:
        raise ImportDataError(f"{label} must include a timezone")
    return parsed.astimezone(timezone.utc)


def _validate_commit_approval(args: argparse.Namespace) -> None:
    if args.warehouse_code != WAREHOUSE_CODE:
        raise ImportDataError(f"Commit requires explicit warehouse code {WAREHOUSE_CODE}")
    if not args.confirm_authoritative_source:
        raise ImportDataError("Commit requires --confirm-authoritative-source")
    if not args.confirm_rollback:
        raise ImportDataError("Commit requires --confirm-rollback after checking the rollback path")
    for value, label in (
        (args.expected_review_hash, "--expected-review-hash"),
        (args.backup_reference, "--backup-reference"),
        (args.rollback_reference, "--rollback-reference"),
    ):
        if not value:
            raise ImportDataError(f"Commit requires {label}")
    if len(args.expected_review_hash) != 64 or any(
        character not in "0123456789abcdefABCDEF" for character in args.expected_review_hash
    ):
        raise ImportDataError("--expected-review-hash must be a SHA-256 hex digest")

    now = datetime.now(timezone.utc)
    for value, label in (
        (args.source_as_of, "--source-as-of"),
        (args.backup_as_of, "--backup-as-of"),
    ):
        if not value:
            raise ImportDataError(f"Commit requires {label}")
        timestamp = _parse_aware_timestamp(value, label)
        age = now - timestamp
        if age < -timedelta(minutes=5) or age > timedelta(hours=24):
            raise ImportDataError(f"{label} must be current and no more than 24 hours old")


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__)
    for label in ("single-catalog", "bundle-catalog", "single-stock", "bundle-stock"):
        parser.add_argument(f"--{label}-csv", type=Path, required=True)
        parser.add_argument(f"--{label}-xlsx", type=Path)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument(
        "--database-dry-run",
        action="store_true",
        help="read the target database and print exact additive changes and conflicts without writing",
    )
    mode.add_argument(
        "--commit",
        action="store_true",
        help="atomically insert only missing, reviewed rows after all approval guards pass",
    )
    parser.add_argument("--expected-review-hash")
    parser.add_argument("--warehouse-code")
    parser.add_argument("--source-as-of")
    parser.add_argument("--confirm-authoritative-source", action="store_true")
    parser.add_argument("--backup-reference")
    parser.add_argument("--backup-as-of")
    parser.add_argument("--rollback-reference")
    parser.add_argument("--confirm-rollback", action="store_true")
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    args = _parser().parse_args(argv)
    try:
        plan = build_import_plan(
            single_catalog_csv=args.single_catalog_csv,
            single_catalog_xlsx=args.single_catalog_xlsx,
            bundle_catalog_csv=args.bundle_catalog_csv,
            bundle_catalog_xlsx=args.bundle_catalog_xlsx,
            single_stock_csv=args.single_stock_csv,
            single_stock_xlsx=args.single_stock_xlsx,
            bundle_stock_csv=args.bundle_stock_csv,
            bundle_stock_xlsx=args.bundle_stock_xlsx,
        )
        if args.commit:
            _validate_commit_approval(args)
        summary = plan.summary(commit_requested=args.commit)
        if args.database_dry_run or args.commit:
            from sqlalchemy import text
            from app.db.session import get_session_factory

            factory = get_session_factory()
            if args.database_dry_run:
                with factory() as db, db.begin():
                    if db.bind is not None and db.bind.dialect.name == "postgresql":
                        db.execute(text("SET TRANSACTION READ ONLY"))
                    preview = database_import_preview(db, plan)
                summary.update(
                    {
                        "database_connection_attempted": True,
                        "database_writes": False,
                        "database_import_preview": preview,
                    }
                )
            else:
                result = _commit_plan(plan, expected_review_hash=args.expected_review_hash)
                summary.update(
                    {
                        "database_connection_attempted": True,
                        "database_writes": True,
                        "filesystem_writes": False,
                        "no_write_guarantee": False,
                        "commit_result": result,
                    }
                )
        print(json.dumps(summary, ensure_ascii=False, indent=2, default=str))
        return 0
    except ImportDataError as exc:
        print(json.dumps({"status": "rejected", "error": str(exc), "database_connection_attempted": False, "database_writes": False, "filesystem_writes": False}, ensure_ascii=False), file=sys.stderr)
        return 2
    except Exception as exc:
        from sqlalchemy.exc import SQLAlchemyError

        if isinstance(exc, SQLAlchemyError):
            print(
                json.dumps(
                    {
                        "status": "rejected",
                        "error": "Database operation failed; no transaction was committed.",
                        "database_connection_attempted": True,
                        "database_writes": False,
                        "filesystem_writes": False,
                    },
                    ensure_ascii=False,
                ),
                file=sys.stderr,
            )
            return 2
        raise


if __name__ == "__main__":
    raise SystemExit(main())
