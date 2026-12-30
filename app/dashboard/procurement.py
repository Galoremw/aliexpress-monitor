"""Standalone procurement workbench page route."""

from fastapi import APIRouter, Depends, Request
from fastapi.responses import HTMLResponse
from fastapi.templating import Jinja2Templates
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.auth import require_page_auth
from app.db.models import Warehouse
from app.db.session import get_db

router = APIRouter(include_in_schema=False, dependencies=[Depends(require_page_auth)])
templates = Jinja2Templates(directory="app/templates")


@router.get("/procurement", response_class=HTMLResponse)
def procurement_page(request: Request, db: Session = Depends(get_db)) -> HTMLResponse:
    warehouses = list(db.scalars(select(Warehouse).order_by(Warehouse.name, Warehouse.id)))
    default = next((row for row in warehouses if row.code == "WH_TX"), None)
    if default is None:
        default = db.get(Warehouse, 3) or next((row for row in warehouses if row.is_default), None)
    return templates.TemplateResponse(
        request,
        "procurement.html",
        {
            "request": request,
            "warehouses": warehouses,
            "default_warehouse_id": default.id if default else None,
        },
    )
