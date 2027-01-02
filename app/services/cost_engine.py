"""Cost and gross-margin calculations for managed GSP order lines."""

from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal, ROUND_HALF_UP

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.db.models import CommodityProduct


MONEY_QUANTUM = Decimal("0.0001")
RATE_QUANTUM = Decimal("0.0001")


def normalize_sku(value: str | None) -> str:
    return "".join((value or "").strip().upper().split())


@dataclass(frozen=True)
class ManagedOrderCost:
    unit_cost: Decimal | None
    unit_gross_profit: Decimal | None
    gross_profit: Decimal | None
    gross_margin_rate: Decimal | None


def calculate_managed_order_cost(
    db: Session,
    *,
    merchant_sku: str | None,
    unit_supply_price: Decimal | None,
    quantity: int,
    cost_by_sku: dict[str, Decimal] | None = None,
) -> ManagedOrderCost:
    """Match exact merchant SKU to commodity_products.cost_price and calculate margin.

    The inventory foundation in this repository stores SKU definitions and their
    current unit costs on ``commodity_products``; stock quantity lives separately
    in ``inventory_stocks``. Unknown SKUs intentionally have no inferred cost.
    """

    normalized = normalize_sku(merchant_sku)
    unit_cost = None
    if cost_by_sku is not None:
        unit_cost = cost_by_sku.get(normalized)
    elif normalized:
        products = db.scalars(select(CommodityProduct)).all()
        product = next((row for row in products if normalize_sku(row.sku) == normalized), None)
        unit_cost = Decimal(product.cost_price) if product is not None else None

    unit_cost = _money(Decimal(unit_cost)) if unit_cost is not None else None
    if unit_cost is None or unit_supply_price is None:
        return ManagedOrderCost(unit_cost, None, None, None)

    unit_price = _money(Decimal(unit_supply_price))
    unit_gross_profit = _money(unit_price - unit_cost)
    gross_profit = _money(unit_gross_profit * quantity)
    margin_rate = (
        (unit_gross_profit / unit_price * Decimal("100")).quantize(
            RATE_QUANTUM, rounding=ROUND_HALF_UP
        )
        if unit_price > 0
        else None
    )
    return ManagedOrderCost(unit_cost, unit_gross_profit, gross_profit, margin_rate)


def _money(value: Decimal) -> Decimal:
    return value.quantize(MONEY_QUANTUM, rounding=ROUND_HALF_UP)


def load_sku_costs(db: Session) -> dict[str, Decimal]:
    return {
        normalized: Decimal(product.cost_price)
        for product in db.scalars(select(CommodityProduct)).all()
        if (normalized := normalize_sku(product.sku))
    }
