"""Read and synchronize AliExpress managed sales orders."""

from __future__ import annotations

from datetime import date, datetime, time, timezone
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
from typing import Any, Mapping

from sqlalchemy import case, func, or_, select
from sqlalchemy.orm import Session, selectinload

from app.db.models import CommodityProduct, SalesOrder, SalesOrderItem

MONEY_QUANTUM = Decimal("0.0001")


def _money(value: Any, *, default: Decimal = Decimal("0")) -> Decimal:
    if value is None or value == "":
        return default
    try:
        result = Decimal(str(value))
    except (InvalidOperation, ValueError, TypeError) as exc:
        raise ValueError("order price must be a number") from exc
    if not result.is_finite() or result < 0:
        raise ValueError("order price must be a non-negative number")
    return result.quantize(MONEY_QUANTUM, rounding=ROUND_HALF_UP)


def _as_datetime(value: Any) -> datetime | None:
    if value is None or value == "":
        return None
    if isinstance(value, datetime):
        return value
    if isinstance(value, date):
        return datetime.combine(value, time.min, tzinfo=timezone.utc)
    return datetime.fromisoformat(str(value).replace("Z", "+00:00"))


def _normalize_date(value: date | datetime | str | None, *, end: bool = False) -> datetime | None:
    if value is None or value == "":
        return None
    if isinstance(value, datetime):
        return value
    if isinstance(value, str):
        parsed = date.fromisoformat(value)
    else:
        parsed = value
    day_time = time.max if end else time.min
    return datetime.combine(parsed, day_time, tzinfo=timezone.utc)


def _conditions(
    *,
    store_name: str | None = None,
    status: str | None = None,
    order_type: str | None = None,
    keyword: str | None = None,
    date_from: date | datetime | str | None = None,
    date_to: date | datetime | str | None = None,
) -> list[Any]:
    conditions: list[Any] = []
    if store_name:
        conditions.append(SalesOrder.store_name == store_name)
    if status:
        conditions.append(SalesOrder.status == status)
    if order_type:
        conditions.append(SalesOrder.order_type == order_type)
    if keyword and keyword.strip():
        match = f"%{keyword.strip()}%"
        conditions.append(
            or_(
                SalesOrder.order_no.ilike(match),
                SalesOrder.items.any(SalesOrderItem.sku.ilike(match)),
            )
        )
    start = _normalize_date(date_from)
    finish = _normalize_date(date_to, end=True)
    if start:
        conditions.append(SalesOrder.created_at >= start)
    if finish:
        conditions.append(SalesOrder.created_at <= finish)
    return conditions


def list_sales_orders(
    db: Session,
    *,
    store_name: str | None = None,
    status: str | None = None,
    order_type: str | None = None,
    keyword: str | None = None,
    date_from: date | datetime | str | None = None,
    date_to: date | datetime | str | None = None,
    page: int = 1,
    page_size: int = 25,
) -> tuple[list[SalesOrder], int]:
    """Return one page and the filtered total for the sales order workbench."""
    if page < 1 or page_size < 1:
        raise ValueError("page and page_size must be positive")
    conditions = _conditions(
        store_name=store_name,
        status=status,
        order_type=order_type,
        keyword=keyword,
        date_from=date_from,
        date_to=date_to,
    )
    count_statement = select(func.count()).select_from(SalesOrder)
    if conditions:
        count_statement = count_statement.where(*conditions)
    total = int(db.scalar(count_statement) or 0)
    statement = (
        select(SalesOrder)
        .options(selectinload(SalesOrder.items))
        .order_by(SalesOrder.created_at.desc(), SalesOrder.id.desc())
        .offset((page - 1) * page_size)
        .limit(page_size)
    )
    if conditions:
        statement = statement.where(*conditions)
    return list(db.scalars(statement).all()), total


def sales_orders_summary(
    db: Session,
    *,
    store_name: str | None = None,
    status: str | None = None,
    order_type: str | None = None,
    keyword: str | None = None,
    date_from: date | datetime | str | None = None,
    date_to: date | datetime | str | None = None,
) -> dict[str, int | Decimal]:
    """Calculate order counts and financial totals for the same filter scope."""
    conditions = _conditions(
        store_name=store_name,
        status=status,
        order_type=order_type,
        keyword=keyword,
        date_from=date_from,
        date_to=date_to,
    )
    counts = select(
        func.count(SalesOrder.id),
        func.coalesce(
            func.sum(case((SalesOrder.status == "PENDING_SHIP", 1), else_=0)), 0
        ),
        func.coalesce(
            func.sum(
                case(
                    (
                        (SalesOrder.status.in_(("PENDING_ACCEPTANCE", "PENDING_SHIP")))
                        & (SalesOrder.order_type == "JIT"),
                        1,
                    ),
                    else_=0,
                )
            ),
            0,
        ),
    ).select_from(SalesOrder)
    if conditions:
        counts = counts.where(*conditions)
    total_orders, pending_ship_orders, pending_jit_orders = db.execute(counts).one()

    line_totals = select(
        func.coalesce(func.sum(SalesOrderItem.quantity), 0),
        func.coalesce(func.sum(case((SalesOrderItem.supply_price_known.is_(True), SalesOrderItem.total_supply_amount), else_=0)), 0),
        func.coalesce(func.sum(SalesOrderItem.total_cost_amount), 0),
        func.coalesce(func.sum(case((SalesOrderItem.supply_price_known.is_(True), SalesOrderItem.estimated_gross_profit), else_=0)), 0),
    ).select_from(SalesOrderItem).join(SalesOrder, SalesOrder.id == SalesOrderItem.order_id)
    if conditions:
        line_totals = line_totals.where(*conditions)
    total_quantity, supply_total, cost_total, profit_total = db.execute(line_totals).one()
    supply_total = Decimal(str(supply_total or 0)).quantize(MONEY_QUANTUM)
    cost_total = Decimal(str(cost_total or 0)).quantize(MONEY_QUANTUM)
    profit_total = Decimal(str(profit_total or 0)).quantize(MONEY_QUANTUM)
    margin_rate = (
        (profit_total / supply_total * Decimal("100")).quantize(Decimal("0.01"))
        if supply_total
        else Decimal("0.00")
    )
    return {
        "total_orders": int(total_orders or 0),
        "pending_ship_orders": int(pending_ship_orders or 0),
        "pending_jit_orders": int(pending_jit_orders or 0),
        "total_quantity": int(total_quantity or 0),
        "total_items": int(total_quantity or 0),
        "total_supply_amount": supply_total,
        "total_cost_amount": cost_total,
        "estimated_gross_profit": profit_total,
        # Expressed as percentage points, e.g. Decimal("24.50") means 24.50%.
        "average_gross_margin_rate": margin_rate,
    }


def sync_or_create_sales_order(
    db: Session,
    order_data: Mapping[str, Any] | None = None,
    **order_fields: Any,
) -> SalesOrder:
    """Upsert an order and replace its current lines from an API payload.

    SKU matching is case-insensitive after trimming whitespace. An explicitly
    supplied line cost is retained; otherwise the matched commodity cost is
    snapshotted onto the line.
    """
    payload = dict(order_data or {})
    payload.update(order_fields)
    order_no = str(payload.get("order_no") or "").strip()
    if not order_no:
        raise ValueError("order_no is required")
    has_lines = "items" in payload
    lines = payload.get("items") or []
    if has_lines and not isinstance(lines, list):
        raise ValueError("items must be a list")

    order = db.scalar(select(SalesOrder).where(SalesOrder.order_no == order_no))
    if order is None:
        order = SalesOrder(order_no=order_no)
        db.add(order)
    for field in (
        "store_name",
        "order_type",
        "status",
        "tracking_number",
        "fulfillment_status",
    ):
        if field in payload:
            value = payload[field]
            setattr(order, field, value.strip() if isinstance(value, str) else value)
    if "deadline_at" in payload:
        order.deadline_at = _as_datetime(payload["deadline_at"])
    if "shipped_at" in payload:
        order.shipped_at = _as_datetime(payload["shipped_at"])

    if has_lines:
        order.items.clear()
    for line in (lines if has_lines else []):
        if not isinstance(line, Mapping):
            raise ValueError("each order item must be an object")
        sku = str(line.get("sku") or "").strip()
        product = None
        if sku:
            product = db.scalar(
                select(CommodityProduct).where(
                    func.lower(CommodityProduct.sku) == sku.lower()
                )
            )
        quantity = int(line.get("quantity") or 0)
        if quantity < 1:
            raise ValueError("order item quantity must be positive")
        supply_price = _money(line.get("supply_price", line.get("supply_price_each")))
        supplied_cost = line.get("cost_price")
        supply_price_known = line.get("supply_price_known", True) is not False
        cost_price = (
            _money(supplied_cost)
            if supplied_cost is not None and supplied_cost != ""
            else _money(product.cost_price if product else None)
        )
        item = SalesOrderItem(
            product=product,
            sku=sku,
            product_title=str(
                line.get("product_title")
                or line.get("title")
                or (product.name_zh if product else "")
            ).strip(),
            image_url=line.get("image_url") or None,
            quantity=quantity,
            supply_price=supply_price,
            supply_price_known=supply_price_known,
            cost_price=cost_price,
            total_supply_amount=(supply_price * quantity).quantize(MONEY_QUANTUM) if supply_price_known else Decimal("0"),
            total_cost_amount=(cost_price * quantity).quantize(MONEY_QUANTUM),
            estimated_gross_profit=((supply_price - cost_price) * quantity).quantize(
                MONEY_QUANTUM
            ) if supply_price_known else Decimal("0"),
        )
        order.items.append(item)

    order.updated_at = datetime.now(timezone.utc)
    db.flush()
    return order
