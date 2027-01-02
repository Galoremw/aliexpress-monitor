from contextlib import asynccontextmanager

from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import HTMLResponse
from fastapi.templating import Jinja2Templates

from app.api.router import router
from app.api.reviews import router as reviews_router
from app.api.auth import router as auth_router
from app.api.pricing import router as pricing_router
from app.api.erp import router as erp_router
from app.api.erp_orders import router as erp_orders_router
from app.api.procurement import router as procurement_router
from app.api.procurement_mappings import router as procurement_mappings_router
from app.core.config import get_settings
from app.db.session import get_session_factory
from app.core.auth import ensure_bootstrap_admin
from app.listing_upload_limit import ListingUploadBodyLimitMiddleware
from app.public_static import PublicStaticFiles
from app.scheduler import create_scheduler
from app.dashboard.router import router as dashboard_router
from app.dashboard.pricing import router as pricing_page_router
from app.dashboard.erp import router as erp_page_router

settings = get_settings()
# Keep the first-party local and Pages entry points available even when a
# deployment still has an older FRONTEND_ALLOWED_ORIGINS secret configured.
configured_frontend_origins = [
    origin.strip() for origin in settings.frontend_allowed_origins.split(",") if origin.strip()
]
allowed_frontend_origins = list(
    dict.fromkeys(
        configured_frontend_origins
        + [
            "https://galoremw.github.io",
            "http://127.0.0.1:3000",
            "http://localhost:3000",
        ]
    )
)


@asynccontextmanager
async def lifespan(app: FastAPI):
    with get_session_factory()() as db:
        ensure_bootstrap_admin(db)
    scheduler = create_scheduler(settings)
    app.state.scheduler = scheduler
    if settings.scheduler_enabled:
        scheduler.start()
    try:
        yield
    finally:
        if scheduler.running:
            scheduler.shutdown(wait=False)


app = FastAPI(title=settings.app_name, version="0.1.0", lifespan=lifespan)
app.add_middleware(ListingUploadBodyLimitMiddleware)
templates = Jinja2Templates(directory="app/templates")
app.add_middleware(
    CORSMiddleware,
    allow_origins=allowed_frontend_origins + ["http://127.0.0.1:8000", "http://localhost:8000"],
    allow_origin_regex=settings.extension_allowed_origin_regex,
    allow_methods=["GET", "POST", "PATCH", "OPTIONS"],
    allow_headers=["Content-Type", "Authorization"],
    allow_credentials=True,
)
app.include_router(router)
app.include_router(reviews_router)
app.include_router(auth_router)
app.include_router(dashboard_router)
app.include_router(pricing_router)
app.include_router(erp_router)
app.include_router(erp_orders_router)
app.include_router(procurement_router)
app.include_router(procurement_mappings_router)
app.include_router(pricing_page_router)
app.include_router(erp_page_router)
app.mount("/static", PublicStaticFiles(directory="app/static"), name="static")


@app.get("/login", response_class=HTMLResponse, include_in_schema=False)
def login_page(request: Request) -> HTMLResponse:
    return templates.TemplateResponse(request, "login.html")


@app.get("/health", tags=["system"])
def health() -> dict[str, str]:
    return {"status": "ok"}
