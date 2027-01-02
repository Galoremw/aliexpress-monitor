"""Strict importer for the 13-column Dianxiaomi JIT preparation CSV contract.

This is intentionally not a general Dianxiaomi export reader. The headers were
reported as checked in the authenticated UI, but no uploaded native CSV has
verified its values, encoding, or date semantics.
"""

from __future__ import annotations

import csv
import io
import re
from dataclasses import dataclass, field
from datetime import datetime, timezone
from decimal import Decimal, InvalidOperation
from itertools import batched
from typing import Any
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.db.models import CommodityProduct, SalesOrder, SalesOrderItem

TEMPLATE_ID = "dianxiaomi-jit-prep-13col-v1"
EXPECTED_HEADERS = (
    "备货单号",
    "发货单号",
    "店铺账号",
    "收货仓库",
    "发货仓库",
    "商品编码",
    "货品名称",
    "货品数量",
    "供货单价",
    "创建时间",
    "预计发货时间",
    "最晚到仓时间",
    "订单状态",
)
MAX_CSV_BYTES = 20 * 1024 * 1024
MAX_DATA_ROWS = 25_000
MONEY_QUANTUM = Decimal("0.0001")
MAX_LINE_AMOUNT = Decimal("999999.9999")  # Numeric(10, 4) for both unit prices and line totals
MAX_ORDER_QUANTITY = 2_147_483_647

STATUS_VALUES = {
    "待接单": "PENDING_ACCEPTANCE",
    "待发货": "PENDING_SHIP",
    "待收货": "WAITING_RECEIPT",
    "部分收货": "PARTIALLY_RECEIVED",
    "已完成": "COMPLETED",
    "已取消": "CANCELED",
    "已终止": "TERMINATED",
}
_INTEGER_RE = re.compile(r"^[0-9]+$")
_MONEY_RE = re.compile(r"^[0-9]+(?:\.[0-9]{1,4})?$")
_DATETIME_RE = re.compile(r"^[0-9]{4}-[0-9]{2}-[0-9]{2} [0-9]{2}:[0-9]{2}:[0-9]{2}$")
_DATETIME_FORMAT = "%Y-%m-%d %H:%M:%S"


@dataclass(frozen=True)
class ImportedItem:
    sku: str
    title: str
    quantity: int
    supply_price: Decimal


@dataclass(frozen=True)
class ImportedOrder:
    order_no: str
    shipping_order_no: str | None
    store_name: str
    receiving_warehouse: str | None
    shipping_warehouse: str | None
    status: str
    order_type: str
    deadline_at: datetime | None
    estimated_ship_at: datetime | None
    created_at: datetime
    items: tuple[ImportedItem, ...]


@dataclass
class _OrderBuilder:
    order_no: str
    shipping_order_no: str | None
    store_name: str
    receiving_warehouse: str | None
    shipping_warehouse: str | None
    status: str
    order_type: str
    deadline_at: datetime | None
    estimated_ship_at: datetime | None
    created_at: datetime
    items: list[ImportedItem] = field(default_factory=list)
    seen_skus: set[str] = field(default_factory=set)


def _text(value: str, *, row_number: int, header: str, max_length: int) -> str:
    cleaned = value.strip()
    if not cleaned:
        raise ValueError(f"row {row_number}: {header} is required")
    if len(cleaned) > max_length:
        raise ValueError(f"row {row_number}: {header} is too long")
    if any(ord(character) < 32 and character not in "\t" for character in cleaned):
        raise ValueError(f"row {row_number}: {header} contains a control character")
    return cleaned


def _optional_text(value: str, *, row_number: int, header: str, max_length: int) -> str | None:
    cleaned = value.strip()
    if not cleaned:
        return None
    if len(cleaned) > max_length:
        raise ValueError(f"row {row_number}: {header} is too long")
    if any(ord(character) < 32 and character not in "\t" for character in cleaned):
        raise ValueError(f"row {row_number}: {header} contains a control character")
    return cleaned


def _datetime_value(
    value: str,
    *,
    row_number: int,
    header: str,
    local_timezone: ZoneInfo,
    required: bool,
) -> datetime | None:
    cleaned = value.strip()
    if not cleaned:
        if required:
            raise ValueError(f"row {row_number}: {header} is required")
        return None
    if not _DATETIME_RE.fullmatch(cleaned):
        raise ValueError(f"row {row_number}: {header} must use YYYY-MM-DD HH:MM:SS")
    try:
        naive = datetime.strptime(cleaned, _DATETIME_FORMAT)
    except ValueError as exc:
        raise ValueError(
            f"row {row_number}: {header} must use YYYY-MM-DD HH:MM:SS"
        ) from exc
    return naive.replace(tzinfo=local_timezone).astimezone(timezone.utc)


def _quantity_value(value: str, *, row_number: int) -> int:
    cleaned = value.strip()
    if not _INTEGER_RE.fullmatch(cleaned):
        raise ValueError(f"row {row_number}: 货品数量 must be a whole number")
    quantity = int(cleaned)
    if not 1 <= quantity <= MAX_ORDER_QUANTITY:
        raise ValueError(f"row {row_number}: 货品数量 is outside the supported range")
    return quantity


def _price_value(value: str, *, row_number: int) -> Decimal:
    cleaned = value.strip()
    if not _MONEY_RE.fullmatch(cleaned):
        raise ValueError(f"row {row_number}: 供货单价 must be a non-negative decimal with at most 4 places")
    try:
        price = Decimal(cleaned)
    except InvalidOperation as exc:
        raise ValueError(f"row {row_number}: 供货单价 is invalid") from exc
    if not price.is_finite() or price > MAX_LINE_AMOUNT:
        raise ValueError(f"row {row_number}: 供货单价 is outside the supported range")
    return price.quantize(MONEY_QUANTUM)


def parse_dianxiaomi_jit_prep_csv(
    content: bytes, *, timezone_name: str
) -> list[ImportedOrder]:
    """Validate the exact 13-column UTF-8-BOM CSV before touching the database."""
    if not content:
        raise ValueError("CSV is empty")
    if len(content) > MAX_CSV_BYTES:
        raise ValueError("CSV exceeds the 20 MiB import limit")
    if not content.startswith(b"\xef\xbb\xbf"):
        raise ValueError("CSV must be UTF-8 with a byte-order mark")
    try:
        text = content.decode("utf-8-sig")
    except UnicodeDecodeError as exc:
        raise ValueError("CSV is not valid UTF-8") from exc
    try:
        local_timezone = ZoneInfo(timezone_name)
    except (ZoneInfoNotFoundError, ValueError) as exc:
        raise ValueError("ERP timezone configuration is invalid") from exc

    reader = csv.reader(io.StringIO(text, newline=""), strict=True)
    try:
        headers = next(reader)
    except (StopIteration, csv.Error) as exc:
        raise ValueError("CSV must contain the native 13-column template header row") from exc
    if tuple(headers) != EXPECTED_HEADERS:
        raise ValueError(
            f"CSV headers do not match template {TEMPLATE_ID} exactly and in order"
        )

    builders: dict[str, _OrderBuilder] = {}
    row_count = 0
    try:
        for row_number, values in enumerate(reader, start=2):
            row_count += 1
            if row_count > MAX_DATA_ROWS:
                raise ValueError(f"CSV exceeds the {MAX_DATA_ROWS} row import limit")
            if len(values) != len(EXPECTED_HEADERS):
                raise ValueError(f"row {row_number}: expected exactly 13 columns")
            row = dict(zip(EXPECTED_HEADERS, values, strict=True))
            order_no = _text(row["备货单号"], row_number=row_number, header="备货单号", max_length=128)
            shipping_order_no = _optional_text(
                row["发货单号"], row_number=row_number, header="发货单号", max_length=128
            )
            store_name = _text(row["店铺账号"], row_number=row_number, header="店铺账号", max_length=255)
            receiving_warehouse = _optional_text(
                row["收货仓库"], row_number=row_number, header="收货仓库", max_length=255
            )
            shipping_warehouse = _optional_text(
                row["发货仓库"], row_number=row_number, header="发货仓库", max_length=255
            )
            order_type = "JIT"
            raw_status = row["订单状态"].strip()
            status = STATUS_VALUES.get(raw_status)
            if status is None:
                raise ValueError(f"row {row_number}: unsupported 订单状态")

            sku = _text(row["商品编码"], row_number=row_number, header="商品编码", max_length=128)
            title = _text(row["货品名称"], row_number=row_number, header="货品名称", max_length=512)
            quantity = _quantity_value(row["货品数量"], row_number=row_number)
            supply_price = _price_value(row["供货单价"], row_number=row_number)
            if supply_price * quantity > MAX_LINE_AMOUNT:
                raise ValueError(f"row {row_number}: total supply amount is outside the supported range")
            deadline_at = _datetime_value(
                row["最晚到仓时间"],
                row_number=row_number,
                header="最晚到仓时间",
                local_timezone=local_timezone,
                required=False,
            )
            estimated_ship_at = _datetime_value(
                row["预计发货时间"],
                row_number=row_number,
                header="预计发货时间",
                local_timezone=local_timezone,
                required=False,
            )
            created_at = _datetime_value(
                row["创建时间"],
                row_number=row_number,
                header="创建时间",
                local_timezone=local_timezone,
                required=True,
            )
            assert created_at is not None

            builder = builders.get(order_no)
            if builder is None:
                builder = _OrderBuilder(
                    order_no=order_no,
                    shipping_order_no=shipping_order_no,
                    store_name=store_name,
                    receiving_warehouse=receiving_warehouse,
                    shipping_warehouse=shipping_warehouse,
                    status=status,
                    order_type=order_type,
                    deadline_at=deadline_at,
                    estimated_ship_at=estimated_ship_at,
                    created_at=created_at,
                )
                builders[order_no] = builder
            elif (
                builder.store_name != store_name
                or builder.shipping_order_no != shipping_order_no
                or builder.receiving_warehouse != receiving_warehouse
                or builder.shipping_warehouse != shipping_warehouse
                or builder.status != status
                or builder.order_type != order_type
                or builder.deadline_at != deadline_at
                or builder.estimated_ship_at != estimated_ship_at
                or builder.created_at != created_at
            ):
                raise ValueError(
                    f"row {row_number}: order-level fields conflict for order {order_no}"
                )

            sku_key = sku.casefold()
            if sku_key in builder.seen_skus:
                raise ValueError(
                    f"row {row_number}: duplicate order/SKU pair for order {order_no}"
                )
            builder.seen_skus.add(sku_key)
            builder.items.append(
                ImportedItem(
                    sku=sku,
                    title=title,
                    quantity=quantity,
                    supply_price=supply_price,
                )
            )
    except csv.Error as exc:
        raise ValueError("CSV rows are malformed") from exc

    if not builders:
        raise ValueError("CSV contains no order rows")
    return [
        ImportedOrder(
            order_no=builder.order_no,
            shipping_order_no=builder.shipping_order_no,
            store_name=builder.store_name,
            receiving_warehouse=builder.receiving_warehouse,
            shipping_warehouse=builder.shipping_warehouse,
            status=builder.status,
            order_type=builder.order_type,
            deadline_at=builder.deadline_at,
            estimated_ship_at=builder.estimated_ship_at,
            created_at=builder.created_at,
            items=tuple(builder.items),
        )
        for builder in builders.values()
    ]


def _same_datetime(left: datetime | None, right: datetime | None) -> bool:
    if left is None or right is None:
        return left is right
    # SQLite returns DateTime(timezone=True) values without tzinfo. Imported
    # naive values were stored as UTC, so normalize them for repeat-import
    # comparisons instead of turning every repeat into an update.
    if left.tzinfo is None:
        left = left.replace(tzinfo=timezone.utc)
    if right.tzinfo is None:
        right = right.replace(tzinfo=timezone.utc)
    return left.astimezone(timezone.utc) == right.astimezone(timezone.utc)


def import_dianxiaomi_jit_prep_csv(
    db: Session, content: bytes, *, timezone_name: str
) -> dict[str, int | str]:
    """Validate and flush the batch. The caller owns commit and rollback."""
    orders = parse_dianxiaomi_jit_prep_csv(content, timezone_name=timezone_name)
    order_nos = [order.order_no for order in orders]
    existing_orders: dict[str, SalesOrder] = {}
    for batch in batched(sorted(order_nos), 500):
        existing_batch = db.scalars(
            select(SalesOrder)
            .where(SalesOrder.order_no.in_(batch))
            .order_by(SalesOrder.order_no)
            .with_for_update()
        )
        existing_orders.update((order.order_no, order) for order in existing_batch)

    for incoming in orders:
        existing = existing_orders.get(incoming.order_no)
        if existing is None:
            continue
        if existing.store_name and existing.store_name != incoming.store_name:
            raise ValueError(
                f"order {incoming.order_no}: existing store identity conflicts with the import"
            )
        if existing.order_type != "JIT":
            raise ValueError(f"order {incoming.order_no}: existing order type is not JIT")

    existing_items: dict[int, dict[str, list[SalesOrderItem]]] = {}
    existing_ids = [order.id for order in existing_orders.values()]
    for order_id_batch in batched(existing_ids, 500):
        statement = select(SalesOrderItem).where(SalesOrderItem.order_id.in_(order_id_batch))
        for item in db.scalars(statement):
            existing_items.setdefault(item.order_id, {}).setdefault(item.sku.casefold(), []).append(item)

    # Resolve each SKU once, before modifying any rows. A case-insensitive
    # collision must never choose an arbitrary product or accounting cost.
    products: dict[str, CommodityProduct] = {}
    sku_keys = {item.sku.lower() for order in orders for item in order.items}
    for batch in batched(sku_keys, 500):
        statement = select(CommodityProduct).where(func.lower(CommodityProduct.sku).in_(batch))
        for product in db.scalars(statement):
            key = product.sku.casefold()
            if key in products:
                raise ValueError(f"ambiguous product SKU: {product.sku}")
            products[key] = product

    # Validate every line before staging inserts or updates in the caller's session.
    line_costs: dict[tuple[str, str], Decimal] = {}
    for incoming in orders:
        existing = existing_orders.get(incoming.order_no)
        lines = existing_items.get(existing.id, {}) if existing else {}
        for imported_item in incoming.items:
            key = imported_item.sku.casefold()
            matches = lines.get(key, [])
            if len(matches) > 1:
                raise ValueError(f"order {incoming.order_no}: existing SKU line is ambiguous")
            product = products.get(key)
            cost = matches[0].cost_price if matches else product.cost_price if product else Decimal("0")
            if cost * imported_item.quantity > MAX_LINE_AMOUNT:
                raise ValueError(f"order {incoming.order_no}: total cost is outside the supported range")
            line_costs[incoming.order_no, key] = cost

    result: dict[str, int | str] = {
        "template": TEMPLATE_ID,
        "orders_created": 0,
        "orders_updated": 0,
        "items_created": 0,
        "items_updated": 0,
        "items_unchanged": 0,
        "orders_unchanged": 0,
    }
    for incoming in orders:
        order = existing_orders.get(incoming.order_no)
        is_new_order = order is None
        if order is None:
            order = SalesOrder(order_no=incoming.order_no)
            db.add(order)
            existing_orders[incoming.order_no] = order

        order_changed = is_new_order
        order_values = {
            "store_name": incoming.store_name,
            "order_type": incoming.order_type,
            "status": incoming.status,
            "shipping_order_no": incoming.shipping_order_no,
            "receiving_warehouse": incoming.receiving_warehouse,
            "shipping_warehouse": incoming.shipping_warehouse,
            "deadline_at": incoming.deadline_at,
            "estimated_ship_at": incoming.estimated_ship_at,
            "created_at": incoming.created_at,
        }
        for attribute, value in order_values.items():
            current_value = getattr(order, attribute)
            is_same = (
                _same_datetime(current_value, value)
                if attribute in {"created_at", "deadline_at", "estimated_ship_at"}
                else current_value == value
            )
            if not is_same:
                setattr(order, attribute, value)
                order_changed = True

        line_map = existing_items.get(order.id, {})
        for imported_item in incoming.items:
            key = imported_item.sku.casefold()
            matches = line_map.get(key, [])
            existing_line = matches[0] if matches else None
            product = products.get(key)
            product_id = product.id if product is not None else None
            line_values: dict[str, Any] = {
                "sku": imported_item.sku,
                "product_title": imported_item.title,
                "quantity": imported_item.quantity,
                "supply_price": imported_item.supply_price,
                "supply_price_known": True,
                "product_id": product_id,
                "cost_price": line_costs[incoming.order_no, key],
            }
            line_changed = existing_line is None
            if existing_line is None:
                existing_line = SalesOrderItem(order=order)
                db.add(existing_line)
            for attribute, value in line_values.items():
                if getattr(existing_line, attribute) != value:
                    setattr(existing_line, attribute, value)
                    line_changed = True
            if line_changed:
                result["items_updated" if matches else "items_created"] += 1
                order_changed = True
            else:
                result["items_unchanged"] += 1

        if order_changed:
            if not is_new_order:
                result["orders_updated"] += 1
            else:
                result["orders_created"] += 1
            order.updated_at = datetime.now(timezone.utc)
        else:
            result["orders_unchanged"] += 1

    db.flush()
    return result
