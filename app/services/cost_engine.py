"""SKU cost lookup helpers for managed GSP order imports."""

from __future__ import annotations

from decimal import Decimal, ROUND_HALF_UP

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.db.models import CommodityProduct


MONEY_QUANTUM = Decimal("0.0001")


def normalize_sku(value: str | None) -> str:
    return "".join((value or "").strip().upper().split())


def _money(value: Decimal) -> Decimal:
    return value.quantize(MONEY_QUANTUM, rounding=ROUND_HALF_UP)


def load_sku_costs(db: Session) -> dict[str, Decimal]:
    return {
        normalized: Decimal(product.cost_price)
        for product in db.scalars(select(CommodityProduct)).all()
        if (normalized := normalize_sku(product.sku))
    }
