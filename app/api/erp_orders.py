"""Read-only workbench and finance exports for managed sales orders."""

from __future__ import annotations

import csv
import io
from datetime import date
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from fastapi.responses import StreamingResponse
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.auth import require_authenticated
from app.core.config import get_settings
from app.db.models import SalesOrder
from app.db.session import get_db
from app.services.dianxiaomi_jit_csv_import import (
    MAX_CSV_BYTES,
    TEMPLATE_ID,
    import_dianxiaomi_jit_prep_csv,
)
from app.services.sales_orders import list_sales_orders, sales_orders_summary

router = APIRouter(
    prefix="/api/erp/orders",
    tags=["ERP sales orders"],
    dependencies=[Depends(require_authenticated)],
)
ORDER_STATUS_PATTERN = (
    "^(PENDING_ACCEPTANCE|PENDING_SHIP|SHIPPED|IN_TRANSIT|WAITING_RECEIPT|"
    "PARTIALLY_RECEIVED|DELIVERED|COMPLETED|CANCELED|TERMINATED)$"
)


@router.post("/sync", status_code=503)
def sync_sales_orders_from_dianxiaomi() -> dict[str, Any]:
    """Report that direct Open Platform sync is not enabled.

    The manual CSV importer below accepts only the named 13-column contract;
    this route never calls Dianxiaomi or writes order data.
    """
    return {
        "status": "blocked",
        "code": "DIANXIAOMI_OPEN_API_SYNC_UNAVAILABLE",
        "message": (
            "店小秘开放平台自动同步尚未配置；仅可通过 13 列 JIT 备货单 CSV 手动导入入口导入。"
            "示例数据为合成值，且文件编码尚未用实际导出验证。此请求未调用来源或写入订单数据。"
        ),
        "requirements": [
            "自动 API 同步需提供店小秘主账号可见的开放平台接口文档，核实订单列表方法、分页、字段和全托管 JIT 覆盖。",
            "API app 需符合店小秘主账号计划、审核状态、订单列表查询权限及店铺授权要求；凭证应放在服务端 secret storage。",
        ],
        "source": "dianxiaomi",
        "manual_import_template": TEMPLATE_ID,
        "manual_import_scope": "Exact authenticated-UI header contract; sample values and file encoding remain unverified.",
        "existing_order_tables": ["sales_orders", "sales_order_items"],
        "existing_order_view": "/orders",
        "existing_read_api": "/api/erp/orders/workbench",
    }


async def _read_jit_csv(request: Request) -> bytes:
    content_length = request.headers.get("content-length")
    if content_length:
        try:
            declared_size = int(content_length)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail="Invalid Content-Length") from exc
        if declared_size > MAX_CSV_BYTES:
            raise HTTPException(status_code=413, detail="CSV exceeds the 20 MiB import limit")
    body = bytearray()
    async for chunk in request.stream():
        if len(body) + len(chunk) > MAX_CSV_BYTES:
            raise HTTPException(status_code=413, detail="CSV exceeds the 20 MiB import limit")
        body.extend(chunk)
    return bytes(body)


@router.post(f"/import/{TEMPLATE_ID}")
def import_dianxiaomi_jit_prep_13col_v1(
    content: bytes = Depends(_read_jit_csv),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    """Run CSV validation and the synchronous SQLAlchemy transaction off the event loop."""
    try:
        result = import_dianxiaomi_jit_prep_csv(
            db,
            content,
            timezone_name=get_settings().timezone,
        )
        db.commit()
    except ValueError as exc:
        db.rollback()
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    except Exception:
        db.rollback()
        raise
    return {
        **result,
        "message": "已导入 13 列 JIT 备货单。",
    }


def _serialize_item(item) -> dict[str, Any]:
    return {
        "id": item.id,
        "product_id": item.product_id,
        "sku": item.sku,
        "product_title": item.product_title,
        "image_url": item.image_url,
        "quantity": item.quantity,
        "supply_price": item.supply_price if item.supply_price_known else None,
        "supply_price_known": item.supply_price_known,
        "cost_price": item.cost_price,
        "total_supply_amount": item.total_supply_amount,
        "total_cost_amount": item.total_cost_amount,
        "estimated_gross_profit": item.estimated_gross_profit if item.supply_price_known else None,
        "gross_margin_rate": ((item.supply_price - item.cost_price) / item.supply_price * 100) if item.supply_price_known and item.supply_price > 0 else None,
    }


def _serialize_order(order: SalesOrder) -> dict[str, Any]:
    return {
        "id": order.id,
        "order_no": order.order_no,
        "store_name": order.store_name,
        "order_type": order.order_type,
        "status": order.status,
        "fulfillment_status": order.fulfillment_status,
        "shipping_order_no": order.shipping_order_no,
        "receiving_warehouse": order.receiving_warehouse,
        "shipping_warehouse": order.shipping_warehouse,
        "tracking_number": order.tracking_number,
        "deadline_at": order.deadline_at,
        "estimated_ship_at": order.estimated_ship_at,
        "shipped_at": order.shipped_at,
        "created_at": order.created_at,
        "updated_at": order.updated_at,
        "items": [_serialize_item(item) for item in order.items],
        "total_quantity": sum(item.quantity for item in order.items),
        "total_supply_amount": sum(
            (item.total_supply_amount for item in order.items), start=0
        ),
        "total_cost_amount": sum((item.total_cost_amount for item in order.items), start=0),
        "estimated_gross_profit": sum(
            (item.estimated_gross_profit for item in order.items), start=0
        ),
    }


def _filters(
    store_name: str | None,
    status: str | None,
    order_type: str | None,
    keyword: str | None,
    date_from: date | None,
    date_to: date | None,
) -> dict[str, Any]:
    return {
        "store_name": store_name,
        "status": status,
        "order_type": order_type,
        "keyword": keyword,
        "date_from": date_from,
        "date_to": date_to,
    }


@router.get("/workbench")
def sales_orders_workbench(
    store_name: str | None = Query(default=None, max_length=255),
    status: str | None = Query(default=None, pattern=ORDER_STATUS_PATTERN),
    order_type: str | None = Query(default=None, pattern="^(JIT|备货|零售)$"),
    keyword: str | None = Query(default=None, max_length=256),
    date_from: date | None = None,
    date_to: date | None = None,
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=25, ge=1, le=100),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    filters = _filters(store_name, status, order_type, keyword, date_from, date_to)
    orders, total = list_sales_orders(
        db, **filters, page=page, page_size=page_size
    )
    stores = list(
        db.scalars(
            select(SalesOrder.store_name)
            .where(SalesOrder.store_name != "")
            .distinct()
            .order_by(SalesOrder.store_name)
        )
    )
    return {
        "items": [_serialize_order(order) for order in orders],
        "total": total,
        "page": page,
        "page_size": page_size,
        "stores": stores,
        "summary": sales_orders_summary(db, **filters),
    }


@router.get("/summary")
def sales_orders_summary_api(
    store_name: str | None = Query(default=None, max_length=255),
    status: str | None = Query(default=None, pattern=ORDER_STATUS_PATTERN),
    order_type: str | None = Query(default=None, pattern="^(JIT|备货|零售)$"),
    keyword: str | None = Query(default=None, max_length=256),
    date_from: date | None = None,
    date_to: date | None = None,
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    return sales_orders_summary(
        db,
        **_filters(store_name, status, order_type, keyword, date_from, date_to),
    )


@router.get("/export")
def export_sales_orders_csv(
    store_name: str | None = Query(default=None, max_length=255),
    status: str | None = Query(default=None, pattern=ORDER_STATUS_PATTERN),
    order_type: str | None = Query(default=None, pattern="^(JIT|备货|零售)$"),
    keyword: str | None = Query(default=None, max_length=256),
    date_from: date | None = None,
    date_to: date | None = None,
    db: Session = Depends(get_db),
) -> StreamingResponse:
    filters = _filters(store_name, status, order_type, keyword, date_from, date_to)
    all_orders: list[SalesOrder] = []
    page = 1
    page_size = 500
    while True:
        orders, total = list_sales_orders(
            db, **filters, page=page, page_size=page_size
        )
        all_orders.extend(orders)
        if len(all_orders) >= total or not orders:
            break
        page += 1

    output = io.StringIO(newline="")
    writer = csv.writer(output)
    writer.writerow(
        [
            "订单号",
            "店铺",
            "SKU",
            "商品名",
            "件数",
            "供货价",
            "成本价",
            "总供货额",
            "总成本",
            "毛利",
            "状态",
        ]
    )
    for order in all_orders:
        if order.items:
            for item in order.items:
                writer.writerow(
                    [
                        order.order_no,
                        order.store_name,
                        item.sku,
                        item.product_title,
                        item.quantity,
                        item.supply_price,
                        item.cost_price,
                        item.total_supply_amount,
                        item.total_cost_amount,
                        item.estimated_gross_profit,
                        order.status,
                    ]
                )
        else:
            writer.writerow(
                [order.order_no, order.store_name, "", "", 0, 0, 0, 0, 0, 0, order.status]
            )
    content = output.getvalue().encode("utf-8-sig")
    return StreamingResponse(
        iter([content]),
        media_type="text/csv; charset=utf-8",
        headers={"Content-Disposition": 'attachment; filename="sales-orders.csv"'},
    )
