"""Authenticated GSP order import into the canonical ERP sales-order workbench."""

from __future__ import annotations

from datetime import datetime, timezone
from decimal import Decimal
from typing import Any, Literal
from urllib.parse import urlparse

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel, ConfigDict, Field, field_validator
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.core.auth import require_authenticated
from app.db.models import CommodityProduct, ManagedOrdersSyncState, SalesOrder, SalesOrderItem
from app.db.session import get_db
from app.services.cost_engine import load_sku_costs, normalize_sku
from app.services.sales_orders import sales_orders_summary, sync_or_create_sales_order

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
    # Accepted for compatibility with extension builds that sent them; ignored.
    fulfillment_status: str | None = Field(default=None, max_length=128)
    source_payload: dict[str, Any] | None = None


class ManagedOrderImport(BaseModel):
    model_config = ConfigDict(extra="forbid")
    order_number: str = Field(min_length=1, max_length=128)
    order_type: Literal["jit", "purchase"] = "jit"
    platform_created_at: datetime | None = None
    fulfillment_deadline_at: datetime | None = None
    fulfillment_deadline_text: str | None = Field(default=None, max_length=128)
    store_name: str | None = Field(default=None, max_length=255)
    fulfillment_status: str | None = Field(default=None, max_length=128)
    source_payload: dict[str, Any] | None = None  # ignored, see ManagedOrderItemImport
    items: list[ManagedOrderItemImport] = Field(default_factory=list, max_length=100)


class ManagedOrdersSyncRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    source_url: str = Field(min_length=1, max_length=2048)
    orders: list[ManagedOrderImport] = Field(min_length=1, max_length=1000)

    @field_validator("source_url")
    @classmethod
    def validate_source_url(cls, value: str) -> str:
        parsed = urlparse(value)
        host = (parsed.hostname or "").lower()
        allowed = ("gsp.aliexpress.com", "supply.aliexpress.com", "csp.aliexpress.com", "dchain-web.aliexpress.com")
        if parsed.scheme != "https" or not any(host == item or host.endswith("." + item) for item in allowed):
            raise ValueError("source_url must be an HTTPS AliExpress seller portal page")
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


def _status_code(value: str | None) -> str:
    text = (value or "").lower()
    if any(token in text for token in ("取消", "cancel")):
        return "CANCELED"
    if any(token in text for token in ("已签收", "已到仓", "完成收货", "delivered")):
        return "DELIVERED"
    if any(token in text for token in ("已发货", "已揽收", "待到仓", "运输中", "transit", "shipped")):
        return "IN_TRANSIT"
    return "PENDING_SHIP"


def _summary(db: Session) -> dict[str, Any]:
    summary = sales_orders_summary(db)
    products = {normalize_sku(row.sku) for row in db.scalars(select(CommodityProduct)).all()}
    lines = db.scalars(select(SalesOrderItem).where(SalesOrderItem.sku != "")).all()
    summary["unmatched_cost_count"] = sum(1 for line in lines if normalize_sku(line.sku) not in products)
    summary["unpriced_item_count"] = db.scalar(
        select(func.count(SalesOrderItem.id)).where(SalesOrderItem.supply_price_known.is_(False))
    ) or 0
    return summary


def _serialize_order(order: SalesOrder) -> dict[str, Any]:
    return {
        "id": order.id,
        "order_number": order.order_no,
        "order_type": "purchase" if order.order_type == "备货" else "jit",
        "platform_created_at": order.created_at,
        "fulfillment_deadline_at": order.deadline_at,
        "fulfillment_status": order.fulfillment_status,
        "store_name": order.store_name,
        "status": order.status,
        "last_synced_at": order.updated_at,
        "items": [
            {
                "id": item.id,
                "merchant_sku": item.sku,
                "item_title": item.product_title,
                "unit_supply_price": item.supply_price if item.supply_price_known else None,
                "quantity": item.quantity,
                "unit_cost": item.cost_price,
                "unit_gross_profit": item.supply_price - item.cost_price if item.supply_price_known else None,
                "gross_profit": item.estimated_gross_profit if item.supply_price_known else None,
                "gross_margin_rate": (
                    (item.supply_price - item.cost_price) / item.supply_price * Decimal("100")
                    if item.supply_price_known and item.supply_price > 0 else None
                ),
            }
            for item in order.items
        ],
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
def update_managed_orders_session(payload: ManagedOrdersSessionUpdate, db: Session = Depends(get_db)) -> dict[str, Any]:
    state = _sync_state(db)
    state.session_status = payload.session_status
    if payload.source_url:
        state.source_url = payload.source_url
    state.last_error = payload.message
    db.commit()
    return {"session_status": state.session_status, "last_error": state.last_error}


@router.post("/sync")
def sync_managed_orders(payload: ManagedOrdersSyncRequest, db: Session = Depends(get_db)) -> dict[str, Any]:
    now = datetime.now(timezone.utc)
    state = _sync_state(db)
    cost_by_sku = load_sku_costs(db)
    created_count = updated_count = item_count = unmatched_cost_count = unpriced_item_count = 0
    try:
        for incoming in payload.orders:
            order = db.scalar(select(SalesOrder).where(SalesOrder.order_no == incoming.order_number))
            is_new = order is None
            lines: list[dict[str, Any]] = []
            for line in incoming.items:
                normalized = normalize_sku(line.merchant_sku)
                unit_cost = cost_by_sku.get(normalized)
                if normalized and unit_cost is None:
                    unmatched_cost_count += 1
                if line.unit_supply_price is None:
                    unpriced_item_count += 1
                lines.append({
                    "sku": line.merchant_sku or "",
                    "product_title": line.item_title or "",
                    "quantity": line.quantity,
                    "supply_price": line.unit_supply_price if line.unit_supply_price is not None else 0,
                    "supply_price_known": line.unit_supply_price is not None,
                    "cost_price": unit_cost,
                })
            order = sync_or_create_sales_order(db, {
                "order_no": incoming.order_number,
                "store_name": incoming.store_name or "",
                "order_type": "JIT" if incoming.order_type == "jit" else "备货",
                "status": _status_code(incoming.fulfillment_status),
                "deadline_at": incoming.fulfillment_deadline_at,
                "fulfillment_status": incoming.fulfillment_status,
                "items": lines,
            })
            if incoming.platform_created_at:
                order.created_at = incoming.platform_created_at
            item_count += len(incoming.items)
            if is_new:
                created_count += 1
            else:
                updated_count += 1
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
        "unpriced_item_count": unpriced_item_count,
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
    statement = select(SalesOrder)
    if order_type:
        statement = statement.where(SalesOrder.order_type == ("JIT" if order_type == "jit" else "备货"))
    if status_filter:
        statement = statement.where(SalesOrder.fulfillment_status == status_filter)
    orders = db.scalars(statement.order_by(SalesOrder.created_at.desc(), SalesOrder.id.desc()).offset(offset).limit(limit)).all()
    return [_serialize_order(order) for order in orders]
