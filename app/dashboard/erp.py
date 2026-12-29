"""ERP listing and inventory workbench pages."""

from typing import Any
from urllib.parse import urlsplit

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import HTMLResponse
from fastapi.templating import Jinja2Templates
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.auth import require_page_auth
from app.db.models import ErpStock, Product, ProductListingDraft, ProductSnapshot
from app.db.session import get_db
from app.services.product_presentation import clean_product_title, product_image_url


router = APIRouter(include_in_schema=False, dependencies=[Depends(require_page_auth)])
templates = Jinja2Templates(directory="app/templates")


def _snapshot_images(raw_data: Any) -> list[str]:
    images: list[str] = []
    seen: set[str] = set()

    def walk(value: Any) -> None:
        if isinstance(value, str):
            candidate = value.strip()
            parts = urlsplit(candidate)
            if (
                parts.scheme in {"https", "http"}
                and parts.netloc
                and ("/kf/" in parts.path or parts.path.lower().endswith((".jpg", ".jpeg", ".png", ".webp", ".avif")))
                and candidate not in seen
            ):
                seen.add(candidate)
                images.append(candidate)
        elif isinstance(value, dict):
            for child in value.values():
                walk(child)
        elif isinstance(value, list):
            for child in value:
                walk(child)

    walk(raw_data)
    return images[:12]


def _product_images(db: Session, product_id: int) -> list[str]:
    snapshots = db.scalars(
        select(ProductSnapshot)
        .where(ProductSnapshot.product_id == product_id)
        .order_by(ProductSnapshot.collected_at.desc(), ProductSnapshot.id.desc())
        .limit(4)
    )
    images: list[str] = []
    seen: set[str] = set()
    for snapshot in snapshots:
        raw = snapshot.raw_data if isinstance(snapshot.raw_data, dict) else {}
        primary = product_image_url(raw) or product_image_url(snapshot.raw_payload)
        candidates = ([primary] if primary else []) + _snapshot_images(raw)
        for candidate in candidates:
            if candidate and candidate not in seen:
                seen.add(candidate)
                images.append(candidate)
    return images[:12]


@router.get("/commodity-products", response_class=HTMLResponse)
def commodity_products(request: Request, db: Session = Depends(get_db)) -> HTMLResponse:
    products = list(
        db.scalars(
            select(Product)
            .where(Product.status == "active")
            .order_by(Product.updated_at.desc(), Product.id.desc())
            .limit(500)
        )
    )
    drafts = {
        draft.product_id: draft
        for draft in db.scalars(
            select(ProductListingDraft).where(
                ProductListingDraft.product_id.in_([item.id for item in products])
            )
        )
    } if products else {}
    rows = [
        {
            "product": product,
            "draft": drafts.get(product.id),
            "title": (drafts.get(product.id).optimized_title if drafts.get(product.id) else None)
            or clean_product_title(product.title)
            or product.aliexpress_product_id,
            "image": next(iter(_product_images(db, product.id)), None),
        }
        for product in products
    ]
    return templates.TemplateResponse(
        request,
        "commodity_products.html",
        {"request": request, "rows": rows},
    )


@router.get("/commodity-products/{product_id}/edit", response_class=HTMLResponse)
def product_edit_page(
    product_id: int, request: Request, db: Session = Depends(get_db)
) -> HTMLResponse:
    product = db.get(Product, product_id)
    if product is None:
        raise HTTPException(status_code=404, detail="product not found")
    draft = db.scalar(
        select(ProductListingDraft).where(ProductListingDraft.product_id == product_id)
    )
    return templates.TemplateResponse(
        request,
        "product_edit.html",
        {
            "request": request,
            "product": product,
            "draft": draft,
            "source_title": clean_product_title(product.title) or product.aliexpress_product_id,
            "gallery_images": _product_images(db, product_id),
        },
    )


@router.get("/inventory", response_class=HTMLResponse)
def inventory_page(request: Request, db: Session = Depends(get_db)) -> HTMLResponse:
    stocks = list(
        db.scalars(
            select(ErpStock)
            .join(Product, Product.id == ErpStock.product_id)
            .where(Product.status == "active")
            .order_by(ErpStock.updated_at.desc(), ErpStock.id.desc())
        )
    )
    rows = [
        {"stock": stock, "product": db.get(Product, stock.product_id), "image": next(iter(_product_images(db, stock.product_id)), None)}
        for stock in stocks
    ]
    return templates.TemplateResponse(
        request,
        "inventory.html",
        {"request": request, "rows": rows},
    )
