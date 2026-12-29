"""Scan archived NAS 3D products and seed the warehouse inventory tables.

Examples:
    python scripts/seed_inventory_data.py --dry-run
    python scripts/seed_inventory_data.py --initial-stock 2
"""

from __future__ import annotations

import argparse
import json
import re
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import Any
from xml.etree import ElementTree
from zipfile import BadZipFile, ZipFile

from sqlalchemy import select
from sqlalchemy.orm import Session, sessionmaker

from app.db.models import (
    CommodityProduct,
    InventoryStock,
    InventoryTransaction,
    Warehouse,
    WarehouseLocation,
)
from app.services.inventory import get_or_create_stock


DEFAULT_NAS_ROOT = Path(r"\\192.168.66.115\团队文件-Codex电商运营专用")
IMAGE_EXTENSIONS = {".jpg", ".jpeg", ".png", ".webp", ".gif", ".bmp"}
UNIT_TO_MM = {
    "micron": Decimal("0.001"),
    "millimeter": Decimal("1"),
    "centimeter": Decimal("10"),
    "inch": Decimal("25.4"),
    "foot": Decimal("304.8"),
    "meter": Decimal("1000"),
}


@dataclass(frozen=True)
class ScannedProduct:
    sku: str
    folder: Path
    model_file: Path
    gallery: list[Path]
    dimensions_mm: tuple[Decimal, Decimal, Decimal] | None
    filament_type: str | None
    sliced_weight_g: Decimal | None
    print_duration_minutes: Decimal | None
    title: str | None


@dataclass(frozen=True)
class SeedSummary:
    scanned: int
    products_created: int
    products_updated: int
    stock_rows_created: int
    initial_units_added: int


def scan_archived_products(root: Path = DEFAULT_NAS_ROOT) -> list[ScannedProduct]:
    """Find top-level product folders containing a 3MF and image gallery."""
    if not root.is_dir():
        raise FileNotFoundError(f"NAS archive folder is not available: {root}")

    products: list[ScannedProduct] = []
    for folder in sorted((item for item in root.iterdir() if item.is_dir()), key=lambda p: p.name.casefold()):
        model_files = sorted(
            (candidate for candidate in folder.rglob("*") if candidate.is_file() and candidate.suffix.casefold() == ".3mf"),
            key=lambda p: p.name.casefold(),
        )
        if not model_files:
            continue
        model_file = next(
            (candidate for candidate in model_files if candidate.stem.casefold() == folder.name.casefold()),
            model_files[0],
        )
        gallery = sorted(
            (
                candidate
                for candidate in folder.rglob("*")
                if candidate.is_file() and candidate.suffix.casefold() in IMAGE_EXTENSIONS
            ),
            key=lambda p: str(p.relative_to(folder)).casefold(),
        )
        details = inspect_3mf(model_file)
        products.append(
            ScannedProduct(
                sku=folder.name,
                folder=folder,
                model_file=model_file,
                gallery=gallery,
                dimensions_mm=details["dimensions_mm"],
                filament_type=details["filament_type"],
                sliced_weight_g=details["sliced_weight_g"],
                print_duration_minutes=details["print_duration_minutes"],
                title=details["title"],
            )
        )
    return products


def inspect_3mf(path: Path) -> dict[str, Any]:
    """Read model bounds and common slicer metadata without extracting the archive."""
    result: dict[str, Any] = {
        "dimensions_mm": None,
        "filament_type": None,
        "sliced_weight_g": None,
        "print_duration_minutes": None,
        "title": None,
    }
    try:
        with ZipFile(path) as archive:
            vertices: list[tuple[Decimal, Decimal, Decimal]] = []
            unit_factor = Decimal("1")
            metadata: dict[str, str] = {}
            slicer_settings: dict[str, Any] = {}
            for name in archive.namelist():
                if name.casefold().endswith(".model"):
                    try:
                        root = ElementTree.fromstring(archive.read(name))
                    except ElementTree.ParseError:
                        continue
                    unit = root.attrib.get("unit", "millimeter").casefold()
                    unit_factor = UNIT_TO_MM.get(unit, Decimal("1"))
                    for node in root.iter():
                        local_name = node.tag.rsplit("}", 1)[-1].casefold()
                        if local_name == "vertex":
                            try:
                                vertices.append(
                                    (
                                        Decimal(node.attrib["x"]),
                                        Decimal(node.attrib["y"]),
                                        Decimal(node.attrib["z"]),
                                    )
                                )
                            except (KeyError, InvalidOperation):
                                continue
                        elif local_name == "metadata" and node.text:
                            key = node.attrib.get("name", "").strip().casefold()
                            if key:
                                metadata[key] = node.text.strip()
                elif name.casefold().endswith(".config") and "project_settings" in name.casefold():
                    try:
                        parsed_settings = json.loads(archive.read(name).decode("utf-8"))
                    except (UnicodeDecodeError, json.JSONDecodeError):
                        continue
                    if isinstance(parsed_settings, dict):
                        slicer_settings = parsed_settings
            if vertices:
                axes = list(zip(*vertices, strict=True))
                result["dimensions_mm"] = tuple(
                    ((max(axis) - min(axis)) * unit_factor).quantize(Decimal("0.01"))
                    for axis in axes
                )
            result["title"] = metadata.get("title") or metadata.get("name")
            filament = slicer_settings.get("filament_type")
            if isinstance(filament, list):
                result["filament_type"] = ", ".join(
                    dict.fromkeys(str(item).strip() for item in filament if str(item).strip())
                ) or None
            elif isinstance(filament, str) and filament.strip():
                result["filament_type"] = filament.strip()
            else:
                result["filament_type"] = _metadata_value(
                    metadata, ("filament_type", "filament type", "material")
                )
            result["sliced_weight_g"] = _metadata_decimal(
                metadata, ("sliced_weight_g", "filament_weight", "total_weight", "weight_g")
            )
            result["print_duration_minutes"] = _metadata_duration(
                metadata, ("print_time", "print_duration", "estimated_time")
            )
    except (BadZipFile, OSError):
        return result
    return result


def seed_inventory_data(
    root: Path,
    session_factory: sessionmaker[Session],
    *,
    initial_stock: int = 0,
) -> SeedSummary:
    if initial_stock < 0:
        raise ValueError("initial stock cannot be negative")
    scanned = scan_archived_products(root)
    created = updated = stock_created = units_added = 0
    with session_factory() as db:
        try:
            warehouse = _get_or_create_warehouse(db)
            locations = _get_or_create_locations(db, warehouse.id)
            finished_location = locations["成品区"]
            db.flush()

            for item in scanned:
                product = db.scalar(
                    select(CommodityProduct).where(CommodityProduct.sku == item.sku)
                )
                if product is None:
                    product = CommodityProduct(
                        sku=item.sku,
                        name_zh=item.title or item.sku,
                        name_en=item.title,
                        product_type=_infer_product_type(item.sku),
                        cost_price=Decimal("0"),
                        nas_directory_unc=str(item.folder),
                        model_3mf_filename=str(item.model_file.relative_to(item.folder)),
                        gallery_json=[str(path) for path in item.gallery],
                        source_channel="NAS_ARCHIVE",
                    )
                    db.add(product)
                    db.flush()
                    created += 1
                else:
                    product.nas_directory_unc = str(item.folder)
                    product.model_3mf_filename = str(item.model_file.relative_to(item.folder))
                    product.gallery_json = [str(path) for path in item.gallery]
                    product.source_channel = "NAS_ARCHIVE"
                    if item.title:
                        product.name_zh = item.title
                        product.name_en = item.title
                    updated += 1

                if item.dimensions_mm:
                    product.length_mm, product.width_mm, product.height_mm = item.dimensions_mm
                product.filament_type = item.filament_type or product.filament_type
                if item.sliced_weight_g is not None:
                    product.sliced_weight_g = item.sliced_weight_g
                if item.print_duration_minutes is not None:
                    product.print_duration_minutes = item.print_duration_minutes
                db.flush()

                existing_stock = db.scalar(
                    select(InventoryStock).where(
                        InventoryStock.warehouse_id == warehouse.id,
                        InventoryStock.product_id == product.id,
                    )
                )
                stock = get_or_create_stock(
                    db,
                    warehouse_id=warehouse.id,
                    product_id=product.id,
                    location_id=finished_location.id,
                )
                if existing_stock is None:
                    stock_created += 1
                    stock.location_id = finished_location.id
                    if initial_stock:
                        stock.total_quantity = initial_stock
                        stock.available_quantity = initial_stock
                        db.add(
                            InventoryTransaction(
                                product_id=product.id,
                                warehouse_id=warehouse.id,
                                location_id=finished_location.id,
                                transaction_type="盘点调整",
                                quantity_change=initial_stock,
                                quantity_before=0,
                                quantity_after=initial_stock,
                                unit_cost=product.cost_price,
                                reference_no="NAS-INITIAL-IMPORT",
                                remarks="首批导入时录入的实盘数量",
                                operator_name="seed_inventory_data",
                            )
                        )
                        units_added += initial_stock
            db.commit()
        except Exception:
            db.rollback()
            raise
    return SeedSummary(len(scanned), created, updated, stock_created, units_added)


def _get_or_create_warehouse(db: Session) -> Warehouse:
    warehouse = db.scalar(select(Warehouse).where(Warehouse.code == "WH_TX"))
    if warehouse is None:
        warehouse = Warehouse(code="WH_TX", name="塘厦仓库", is_default=True)
        db.add(warehouse)
        db.flush()
    else:
        warehouse.name = "塘厦仓库"
        warehouse.is_default = True
    for other in db.scalars(select(Warehouse).where(Warehouse.id != warehouse.id)):
        other.is_default = False
    return warehouse


def _get_or_create_locations(db: Session, warehouse_id: int) -> dict[str, WarehouseLocation]:
    shelves = {"成品区": "A-01", "待检区": "B-01", "打包备货区": "C-01"}
    result: dict[str, WarehouseLocation] = {}
    for zone_name, shelf_code in shelves.items():
        location = db.scalar(
            select(WarehouseLocation).where(
                WarehouseLocation.warehouse_id == warehouse_id,
                WarehouseLocation.zone_name == zone_name,
                WarehouseLocation.shelf_code == shelf_code,
            )
        )
        if location is None:
            location = WarehouseLocation(
                warehouse_id=warehouse_id, zone_name=zone_name, shelf_code=shelf_code
            )
            db.add(location)
            db.flush()
        result[zone_name] = location
    return result


def _metadata_value(metadata: dict[str, str], keys: tuple[str, ...]) -> str | None:
    for key, value in metadata.items():
        if any(candidate in key for candidate in keys):
            return value or None
    return None


def _metadata_decimal(metadata: dict[str, str], keys: tuple[str, ...]) -> Decimal | None:
    value = _metadata_value(metadata, keys)
    if value is None:
        return None
    match = re.search(r"-?\d+(?:\.\d+)?", value.replace(",", ""))
    if not match:
        return None
    try:
        return Decimal(match.group())
    except InvalidOperation:
        return None


def _metadata_duration(metadata: dict[str, str], keys: tuple[str, ...]) -> Decimal | None:
    value = _metadata_value(metadata, keys)
    if value is None:
        return None
    if ":" in value:
        parts = value.strip().split(":")
        try:
            numeric = [Decimal(part) for part in parts]
            seconds = sum(part * (60 ** (len(numeric) - index - 1)) for index, part in enumerate(numeric))
            return (seconds / Decimal(60)).quantize(Decimal("0.01"))
        except InvalidOperation:
            return None
    amount = _metadata_decimal({"value": value}, ("value",))
    if amount is None:
        return None
    if "hour" in value.casefold() or value.casefold().endswith("h"):
        return amount * 60
    if "second" in value.casefold() or value.casefold().endswith("s"):
        return (amount / Decimal(60)).quantize(Decimal("0.01"))
    return amount


def _infer_product_type(sku: str) -> str:
    return "BUNDLE" if re.search(r"bundle|set|kit|2pcs|3pcs|套装|组合", sku, re.I) else "SINGLE"


def main() -> int:
    parser = argparse.ArgumentParser(description="Seed archived NAS 3D products and warehouse stock")
    parser.add_argument("--root", type=Path, default=DEFAULT_NAS_ROOT, help="NAS product archive root")
    parser.add_argument(
        "--initial-stock",
        type=int,
        default=0,
        help="opening physical quantity for each newly created SKU stock row (default: 0)",
    )
    parser.add_argument("--dry-run", action="store_true", help="scan and report without database writes")
    args = parser.parse_args()
    try:
        if args.dry_run:
            products = scan_archived_products(args.root)
            print(f"Scanned {len(products)} product folders under {args.root}")
            for product in products:
                dimensions = "x".join(str(value) for value in product.dimensions_mm or ())
                filament = product.filament_type or "unavailable"
                print(
                    f"{product.sku}: 3MF={product.model_file.name}; "
                    f"images={len(product.gallery)}; dimensions_mm={dimensions or 'unavailable'}; "
                    f"filament={filament}; sliced_weight_g={product.sliced_weight_g}; "
                    f"print_minutes={product.print_duration_minutes}"
                )
            return 0
        from app.db.session import get_session_factory

        summary = seed_inventory_data(
            args.root, get_session_factory(), initial_stock=args.initial_stock
        )
    except Exception as exc:
        print(f"Inventory seed failed: {exc}")
        return 1
    print(json.dumps(summary.__dict__, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
