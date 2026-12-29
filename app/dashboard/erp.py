"""Authenticated ERP product listing workbench page."""

from fastapi import APIRouter, Depends, Request
from fastapi.responses import HTMLResponse
from fastapi.templating import Jinja2Templates

from app.core.auth import require_page_auth


router = APIRouter(
    include_in_schema=False,
    dependencies=[Depends(require_page_auth)],
)
templates = Jinja2Templates(directory="app/templates")


@router.get("/product-edit", response_class=HTMLResponse)
@router.get("/product-edit/{draft_id}", response_class=HTMLResponse)
def product_listing_workbench(
    request: Request, draft_id: int | None = None
) -> HTMLResponse:
    return templates.TemplateResponse(
        request,
        "product_edit.html",
        {"request": request, "draft_id": draft_id},
    )
