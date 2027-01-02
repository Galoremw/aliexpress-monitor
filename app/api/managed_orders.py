"""Authenticated GSP managed-order ingestion and reconciliation API."""

from __future__ import annotations

from datetime import datetime, timezone
from decimal import Decimal
from typing import Any, Literal
from urllib.parse import urlparse

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel, ConfigDict, Field, field_validator
from sqlalchemy import func, select
from sqlalchemy.orm import Session, selectinload

from app.core.auth import require_authenticated
from app.db.models import ManagedOrdersSyncState, ManagedSalesOrder, ManagedSalesOrderItem
from app.db.session import get_db
from app.services.cost_engine import calculate_managed_order_cost, load_sku_costs


router = APIRouter(
    prefix="/api/managed-orders",
    tags=["Managed AliExpress orders"],
    dependencies=[Depends(require_authenticated)],
)


class ManagedOrderItemImport(BaseModel):
    model_config = ConfigDict(extra="forbid")

    external_item_id: str | None = Field(default=None, max_length=128)
    merchant_sku: str | None = Field(default=None, max_length=128)
    item_title: str | None = Field(default=None, max_length=512)
    unit_supply_price: Decimal | None = Field(default=None, ge=0, max_digits=14, decimal_places=4)
    quantity: int = Field(default=1, gt=0, le=100000)
    fulfillment_status: str | None = Field(default=None, max_length=128)
    source_payload: dict[str, Any] = Field(default_factory=dict)


class ManagedOrderImport(BaseModel):
    model_config = ConfigDict(extra="forbid")

    order_number: str = Field(min_length=1, max_length=128)
    order_type: Literal["jit", "purchase"] = "jit"
    platform_created_at: datetime | None = None
    fulfillment_deadline_at: datetime | None = None
    fulfillment_deadline_text: str | None = Field(default=None, max_length=128)
    store_name: str | None = Field(default=None, max_length=255)
    fulfillment_status: str | None = Field(default=None, max_length=128)
    source_payload: dict[str, Any] = Field(default_factory=dict)
    items: list[ManagedOrderItemImport] = Field(default_factory=list, max_length=100)


class ManagedOrdersSyncRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    source_url: str = Field(min_length=1, max_length=2048)
    orders: list[ManagedOrderImport] = Field(min_length=1, max_length=200)

    @field_validator("source_url")
    @classmethod
    def validate_source_url(cls, value: str) -> str:
        parsed = urlparse(value)
        host = (parsed.hostname or "").lower()
        if parsed.scheme != "https" or not (host == "gsp.aliexpress.com" or host.endswith(".gsp.aliexpress.com") or host == "supply.aliexpress.com" or host.endswith(".supply.aliexpress.com")):
            raise ValueError("source_url must be an HTTPS GSP or Supply seller page")
        return value


class ManagedOrdersSessionUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    session_status: Literal["valid", "needs_login", "error"]
    source_url: str | None = Field(default=None, max_length=2048)
    message: str | None = Field(default=None, max_length=1000)


def _sync_state(db: Session) -> ManagedOrdersSyncState:
    state = db.get(ManagedOrdersSyncState, 1)
    if state is None:
        state = ManagedOrdersSyncState(id=1, session_status="unknown")
        db.add(state)
        db.flush()
    return state


def _as_number(value: Decimal | None) -> float | None:
    return float(value) if value is not None else None


def _item_read(item: ManagedSalesOrderItem) -> dict[str, Any]:
    return {
        "id": item.id,
        "item_key": item.item_key,
        "external_item_id": item.external_item_id,
        "merchant_sku": item.merchant_sku,
        "item_title": item.item_title,
        "unit_supply_price": _as_number(item.unit_supply_price),
        "quantity": item.quantity,
        "fulfillment_status": item.fulfillment_status,
        "unit_cost": _as_number(item.unit_cost),
        "unit_gross_profit": _as_number(item.unit_gross_profit),
        "gross_profit": _as_number(item.gross_profit),
        "gross_margin_rate": _as_number(item.gross_margin_rate),
    }


def _order_read(order: ManagedSalesOrder) -> dict[str, Any]:
    return {
        "id": order.id,
        "order_number": order.order_number,
        "order_type": order.order_type,
        "platform_created_at": order.platform_created_at,
        "fulfillment_deadline_at": order.fulfillment_deadline_at,
        "fulfillment_deadline_text": order.fulfillment_deadline_text,
        "store_name": order.store_name,
        "fulfillment_status": order.fulfillment_status,
        "source_url": order.source_url,
        "last_synced_at": order.last_synced_at,
        "items": [_item_read(item) for item in order.items],
    }


def _summary(db: Session) -> dict[str, Any]:
    orders = db.scalars(select(ManagedSalesOrder)).all()
    item_count = db.scalar(select(func.count(ManagedSalesOrderItem.id))) or 0
    quantity = db.scalar(select(func.coalesce(func.sum(ManagedSalesOrderItem.quantity), 0))) or 0
    profit_rows = db.scalars(
        select(ManagedSalesOrderItem.gross_profit).where(ManagedSalesOrderItem.gross_profit.is_not(None))
    ).all()
    status_counts: dict[str, int] = {}
    for order in orders:
        key = order.fulfillment_status or "unknown"
        status_counts[key] = status_counts.get(key, 0) + 1
    return {
        "order_count": len(orders),
        "item_count": item_count,
        "quantity": int(quantity),
        "gross_profit": float(sum((Decimal(value) for value in profit_rows), Decimal("0"))),
        "unmatched_cost_count": int(
            db.scalar(
                select(func.count(ManagedSalesOrderItem.id)).where(
                    ManagedSalesOrderItem.merchant_sku.is_not(None),
                    ManagedSalesOrderItem.unit_cost.is_(None),
                )
            )
            or 0
        ),
        "status_counts": status_counts,
    }


@router.get("/status")
def managed_orders_status(db: Session = Depends(get_db)) -> dict[str, Any]:
    state = _sync_state(db)
    result = {
        "session_status": state.session_status,
        "source_url": state.source_url,
        "last_sync_at": state.last_sync_at,
        "last_error": state.last_error,
        "last_order_count": state.last_order_count,
        "last_item_count": state.last_item_count,
        "updated_at": state.updated_at,
        "summary": _summary(db),
    }
    db.commit()
    return result


@router.post("/session")
def update_managed_orders_session(
    payload: ManagedOrdersSessionUpdate, db: Session = Depends(get_db)
) -> dict[str, Any]:
    state = _sync_state(db)
    state.session_status = payload.session_status
    if payload.source_url:
        state.source_url = payload.source_url
    state.last_error = payload.message
    db.commit()
    return {"session_status": state.session_status, "last_error": state.last_error}


@router.post("/sync")
def sync_managed_orders(
    payload: ManagedOrdersSyncRequest, db: Session = Depends(get_db)
) -> dict[str, Any]:
    now = datetime.now(timezone.utc)
    state = _sync_state(db)
    cost_by_sku = load_sku_costs(db)
    created_count = 0
    updated_count = 0
    item_count = 0
    unmatched_cost_count = 0

    try:
        for incoming in payload.orders:
            order = db.scalar(
                select(ManagedSalesOrder).where(
                    ManagedSalesOrder.order_type == incoming.order_type,
                    ManagedSalesOrder.order_number == incoming.order_number,
                )
            )
            if order is None:
                order = ManagedSalesOrder(
                    order_number=incoming.order_number,
                    order_type=incoming.order_type,
                    source_url=payload.source_url,
                )
                db.add(order)
                db.flush()
                created_count += 1
            else:
                updated_count += 1

            order.platform_created_at = incoming.platform_created_at
            order.fulfillment_deadline_at = incoming.fulfillment_deadline_at
            order.fulfillment_deadline_text = incoming.fulfillment_deadline_text
            order.store_name = incoming.store_name
            order.fulfillment_status = incoming.fulfillment_status
            order.source_url = payload.source_url
            order.source_payload = incoming.source_payload
            order.last_synced_at = now

            for line_index, line in enumerate(incoming.items):
                sku_key = "".join((line.merchant_sku or "").strip().upper().split())
                item_key = line.external_item_id or f"{sku_key or 'line'}:{line_index}"
                item = db.scalar(
                    select(ManagedSalesOrderItem).where(
                        ManagedSalesOrderItem.order_id == order.id,
                        ManagedSalesOrderItem.item_key == item_key,
                    )
                )
                if item is None:
                    item = ManagedSalesOrderItem(order_id=order.id, item_key=item_key, quantity=line.quantity)
                    db.add(item)
                item.external_item_id = line.external_item_id
                item.merchant_sku = line.merchant_sku
                item.item_title = line.item_title
                item.unit_supply_price = line.unit_supply_price
                item.quantity = line.quantity
                item.fulfillment_status = line.fulfillment_status or incoming.fulfillment_status
                item.source_payload = line.source_payload
                item.last_synced_at = now
                costs = calculate_managed_order_cost(
                    db,
                    merchant_sku=line.merchant_sku,
                    unit_supply_price=line.unit_supply_price,
                    quantity=line.quantity,
                    cost_by_sku=cost_by_sku,
                )
                item.unit_cost = costs.unit_cost
                item.unit_gross_profit = costs.unit_gross_profit
                item.gross_profit = costs.gross_profit
                item.gross_margin_rate = costs.gross_margin_rate
                item_count += 1
                if line.merchant_sku and costs.unit_cost is None:
                    unmatched_cost_count += 1

        state.session_status = "valid"
        state.source_url = payload.source_url
        state.last_sync_at = now
        state.last_error = None
        state.last_order_count = len(payload.orders)
        state.last_item_count = item_count
        db.commit()
    except Exception:
        db.rollback()
        raise

    return {
        "ok": True,
        "created_count": created_count,
        "updated_count": updated_count,
        "order_count": len(payload.orders),
        "item_count": item_count,
        "unmatched_cost_count": unmatched_cost_count,
        "last_sync_at": now,
        "summary": _summary(db),
    }


@router.get("")
def list_managed_orders(
    order_type: Literal["jit", "purchase"] | None = None,
    status_filter: str | None = Query(default=None, alias="status", max_length=128),
    limit: int = Query(default=250, ge=1, le=500),
    offset: int = Query(default=0, ge=0),
    db: Session = Depends(get_db),
) -> list[dict[str, Any]]:
    statement = select(ManagedSalesOrder).options(selectinload(ManagedSalesOrder.items))
    if order_type:
        statement = statement.where(ManagedSalesOrder.order_type == order_type)
    if status_filter:
        statement = statement.where(ManagedSalesOrder.fulfillment_status == status_filter)
    orders = db.scalars(
        statement.order_by(ManagedSalesOrder.platform_created_at.desc().nullslast(), ManagedSalesOrder.id.desc())
        .offset(offset)
        .limit(limit)
    ).all()
    return [_order_read(order) for order in orders]
