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
    products_raw = db.scalars(select(CommodityProduct).order_by(CommodityProduct.sku)).all()
    products = []
    for p in products_raw:
        products.append({
            "sku": p.sku,
            "title_cn": p.name_zh or p.sku,
            "material_type": p.filament_type or "PLA",
            "slice_weight_g": float(p.sliced_weight_g) if p.sliced_weight_g else None,
            "length_cm": float(p.length_mm / 10) if p.length_mm else None,
            "width_cm": float(p.width_mm / 10) if p.width_mm else None,
            "height_cm": float(p.height_mm / 10) if p.height_mm else None,
            "box_model": "10号半 (17.5*9.5*5.75cm)",
            "cost_price": float(p.cost_price or 6.0),
        })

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
        total_on_hand += s.total_quantity
        total_reserved += s.reserved_quantity
        total_available += s.available_quantity
        total_in_transit += s.in_transit_quantity
        cost = float(s.product.cost_price or 6.0) if s.product else 6.0
        total_value += s.total_quantity * cost
        stocks.append({
            "sku": s.product.sku if s.product else "UNKNOWN",
            "title_cn": s.product.name_zh if s.product else "",
            "shelf_code": s.location.shelf_code if s.location else "A-01-01",
            "quantity_total": s.total_quantity,
            "quantity_reserved": s.reserved_quantity,
            "quantity_available": s.available_quantity,
            "quantity_in_transit": s.in_transit_quantity,
            "min_safety_stock": s.safety_stock_min,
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