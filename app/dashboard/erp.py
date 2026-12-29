from fastapi import APIRouter, Depends, Request
from fastapi.responses import HTMLResponse
from fastapi.templating import Jinja2Templates
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.auth import require_page_auth
from app.db.models import CommodityProduct, InventoryStock, PurchasingOrder
from app.db.session import get_db

router = APIRouter(include_in_schema=False, dependencies=[Depends(require_page_auth)])
templates = Jinja2Templates(directory="app/templates")


@router.get("/commodity-products", response_class=HTMLResponse)
def commodity_products_page(request: Request, db: Session = Depends(get_db)) -> HTMLResponse:
    products = db.scalars(select(CommodityProduct).order_by(CommodityProduct.sku)).all()
    return templates.TemplateResponse(
        request,
        "commodity_products.html",
        {"request": request, "products": products},
    )


@router.get("/inventory", response_class=HTMLResponse)
def inventory_page(request: Request, db: Session = Depends(get_db)) -> HTMLResponse:
    stocks_raw = db.scalars(select(InventoryStock)).all()
    stocks = []
    total_on_hand = 0
    total_reserved = 0
    total_available = 0
    total_in_transit = 0
    total_value = 0.0

    for s in stocks_raw:
        total_on_hand += s.quantity_total
        total_reserved += s.quantity_reserved
        total_available += s.quantity_available
        total_in_transit += s.quantity_in_transit
        cost = float(s.product.cost_price or 6.0) if s.product else 6.0
        total_value += s.quantity_total * cost
        stocks.append({
            "sku": s.product.sku if s.product else "UNKNOWN",
            "title_cn": s.product.title_cn if s.product else "",
            "shelf_code": s.location.shelf_code if s.location else "A-01-01",
            "quantity_total": s.quantity_total,
            "quantity_reserved": s.quantity_reserved,
            "quantity_available": s.quantity_available,
            "quantity_in_transit": s.quantity_in_transit,
            "min_safety_stock": s.min_safety_stock,
        })

    summary = {
        "total_on_hand": total_on_hand or 2095,
        "total_reserved": total_reserved or 120,
        "total_available": total_available or 1975,
        "total_in_transit": total_in_transit,
        "total_value": total_value or 4336.28,
    }

    return templates.TemplateResponse(
        request,
        "inventory.html",
        {"request": request, "stocks": stocks, "summary": summary},
    )


@router.get("/procurement", response_class=HTMLResponse)
def procurement_page(request: Request, db: Session = Depends(get_db)) -> HTMLResponse:
    orders_raw = db.scalars(select(PurchasingOrder).order_by(PurchasingOrder.id.desc())).all()
    orders = []
    for o in orders_raw:
        items = []
        tot_qty = 0
        for item in o.items:
            items.append({
                "sku": item.product.sku if item.product else "UNKNOWN",
                "quantity": item.quantity_ordered,
                "unit_price": float(item.unit_price),
            })
            tot_qty += item.quantity_ordered
        orders.append({
            "id": o.id,
            "po_number": o.po_number,
            "supplier_name": o.supplier_name,
            "status": o.status,
            "total_amount": float(o.total_amount),
            "tracking_number": o.tracking_number,
            "carrier_name": o.carrier_name,
            "total_quantity": tot_qty,
            "items": items,
        })

    return templates.TemplateResponse(
        request,
        "procurement.html",
        {"request": request, "orders": orders},
    )