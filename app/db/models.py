from __future__ import annotations

from datetime import date, datetime, timezone
from decimal import Decimal
from typing import Any

from sqlalchemy import (
    JSON,
    Boolean,
    CheckConstraint,
    Column,
    Date,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    Numeric,
    select,
    String,
    Table,
    Text,
    UniqueConstraint,
    event,
    text,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db.base import Base


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


class User(Base):
    __tablename__ = "users"
    __table_args__ = (
        Index("ix_users_username", "username", unique=True),
        CheckConstraint("role IN ('admin', 'operator')", name="ck_users_role"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    username: Mapped[str] = mapped_column(String(128), nullable=False)
    password_hash: Mapped[str] = mapped_column(String(255), nullable=False)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    role: Mapped[str] = mapped_column(
        String(16), default="operator", server_default="operator", nullable=False
    )
    must_change_password: Mapped[bool] = mapped_column(
        Boolean, default=False, server_default=text("false"), nullable=False
    )
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow, onupdate=utcnow
    )

    sessions: Mapped[list[AuthSession]] = relationship(
        back_populates="user", cascade="all, delete-orphan"
    )


class AuthSession(Base):
    __tablename__ = "auth_sessions"
    __table_args__ = (
        Index("ix_auth_sessions_token_hash", "token_hash", unique=True),
        Index("ix_auth_sessions_expires_at", "expires_at"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    token_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    revoked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

    user: Mapped[User] = relationship(back_populates="sessions")


class Store(Base):
    __tablename__ = "stores"
    __table_args__ = (
        CheckConstraint("status IN ('active', 'inactive')", name="ck_stores_status"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    aliexpress_store_id: Mapped[str | None] = mapped_column(String(128), unique=True)
    name: Mapped[str] = mapped_column(String(255))
    url: Mapped[str] = mapped_column(String(2048), unique=True)
    status: Mapped[str] = mapped_column(String(16), default="active", index=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow, onupdate=utcnow
    )

    products: Mapped[list[Product]] = relationship(
        back_populates="store", cascade="all, delete-orphan"
    )
    daily_metrics: Mapped[list[StoreDailyMetric]] = relationship(back_populates="store")
    discovery_snapshots: Mapped[list[StoreSnapshot]] = relationship(
        back_populates="store", cascade="all, delete-orphan"
    )
    page_discovery_state: Mapped[StorePageDiscoveryState | None] = relationship(
        back_populates="store", cascade="all, delete-orphan", uselist=False
    )


class StorePageDiscoveryState(Base):
    __tablename__ = "store_page_discovery_states"

    store_id: Mapped[int] = mapped_column(
        ForeignKey("stores.id", ondelete="CASCADE"), primary_key=True
    )
    first_orders_url: Mapped[str] = mapped_column(String(2048), nullable=False)
    next_page_url: Mapped[str] = mapped_column(String(2048), nullable=False)
    last_successful_page_url: Mapped[str | None] = mapped_column(String(2048))
    last_scanned_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    last_outcome: Mapped[str | None] = mapped_column(String(32))
    last_error: Mapped[str | None] = mapped_column(Text)

    store: Mapped[Store] = relationship(back_populates="page_discovery_state")


class Product(Base):
    __tablename__ = "products"
    __table_args__ = (
        CheckConstraint("status IN ('active', 'inactive')", name="ck_products_status"),
        CheckConstraint(
            "business_role IN ('SELF', 'COMPETITOR', 'UNCLASSIFIED')",
            name="ck_products_business_role",
        ),
        CheckConstraint(
            "monitor_scope IN ('competitor', 'selection_candidate')",
            name="ck_products_monitor_scope",
        ),
        UniqueConstraint("store_id", "aliexpress_product_id", name="uq_product_store_external"),
        Index("ix_products_store_status", "store_id", "status"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    store_id: Mapped[int] = mapped_column(ForeignKey("stores.id", ondelete="CASCADE"))
    aliexpress_product_id: Mapped[str] = mapped_column(String(128), index=True)
    url: Mapped[str] = mapped_column(String(2048), unique=True)
    title: Mapped[str | None] = mapped_column(String(1024))
    status: Mapped[str] = mapped_column(String(16), default="active", index=True)
    pool_reset_reactivation_eligible: Mapped[bool] = mapped_column(
        Boolean, default=False, server_default=text("false"), nullable=False
    )
    business_role: Mapped[str] = mapped_column(String(16), default="UNCLASSIFIED", index=True)
    monitor_scope: Mapped[str] = mapped_column(
        String(32), default="competitor", server_default="competitor", nullable=False, index=True
    )
    discovery_source: Mapped[str] = mapped_column(String(32), default="manual")
    discovery_rank: Mapped[int | None] = mapped_column(Integer)
    discovered_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow, onupdate=utcnow
    )

    store: Mapped[Store] = relationship(back_populates="products")
    snapshots: Mapped[list[ProductSnapshot]] = relationship(
        back_populates="product", cascade="all, delete-orphan"
    )
    daily_metrics: Mapped[list[ProductDailyMetric]] = relationship(back_populates="product")
    collection_attempts: Mapped[list[CollectionAttempt]] = relationship(
        back_populates="product", cascade="all, delete-orphan"
    )
    manual_collection_tasks: Mapped[list[ManualCollectionTask]] = relationship(
        back_populates="product", cascade="all, delete-orphan"
    )
    reviews: Mapped[list[ProductReview]] = relationship(
        back_populates="product", cascade="all, delete-orphan"
    )
    selection_candidate: Mapped[SelectionCandidate | None] = relationship(
        back_populates="product", cascade="all, delete-orphan", uselist=False
    )
    review_collection_tasks: Mapped[list[ReviewCollectionTask]] = relationship(
        back_populates="product", cascade="all, delete-orphan"
    )


class ListingComplianceTemplate(Base):
    """Shop or category defaults for customs declarations and shipping metadata."""

    __tablename__ = "listing_compliance_templates"
    __table_args__ = (
        UniqueConstraint(
            "store_name", "category_path", name="uq_listing_compliance_template_scope"
        ),
        CheckConstraint(
            "length(trim(store_name)) > 0 OR length(trim(category_path)) > 0",
            name="ck_listing_compliance_template_scope_nonempty",
        ),
        Index(
            "ix_listing_compliance_template_scope_active",
            "store_name",
            "category_path",
            "is_active",
        ),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(128), default="", server_default="", nullable=False)
    store_name: Mapped[str] = mapped_column(String(255), default="", server_default="", nullable=False)
    category_path: Mapped[str] = mapped_column(String(512), default="", server_default="", nullable=False)
    defaults_json: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict, nullable=False)
    responsible_person_options_json: Mapped[list[dict[str, Any]]] = mapped_column(
        JSON, default=list, nullable=False
    )
    is_active: Mapped[bool] = mapped_column(
        Boolean, default=True, server_default=text("true"), nullable=False
    )
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow, onupdate=utcnow, nullable=False
    )


class ProductListingDraft(Base):
    """Channel-ready product listing draft used by the ERP workbench."""

    __tablename__ = "product_listing_drafts"
    __table_args__ = (
        CheckConstraint(
            "platform IN ('aliexpress', 'managed')", name="ck_listing_drafts_platform"
        ),
        CheckConstraint("status IN ('DRAFT', 'READY')", name="ck_listing_drafts_status"),
        Index("ix_listing_drafts_updated_at", "updated_at"),
        Index("ix_listing_drafts_platform_status", "platform", "status"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    product_id: Mapped[int | None] = mapped_column(
        ForeignKey("products.id", ondelete="SET NULL"), nullable=True
    )
    platform: Mapped[str] = mapped_column(
        String(32), default="aliexpress", server_default="aliexpress", nullable=False
    )
    store_name: Mapped[str] = mapped_column(
        String(255), default="", server_default="", nullable=False
    )
    title: Mapped[str] = mapped_column(
        String(512), default="", server_default="", nullable=False
    )
    category_path: Mapped[str] = mapped_column(
        String(512), default="", server_default="", nullable=False
    )
    compliance_template_id: Mapped[int | None] = mapped_column(
        ForeignKey("listing_compliance_templates.id", ondelete="SET NULL")
    )
    compliance_json: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict, nullable=False)
    sku_config_json: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict, nullable=False)
    attributes_json: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict, nullable=False)
    variants_json: Mapped[list[dict[str, Any]]] = mapped_column(JSON, default=list, nullable=False)
    images_json: Mapped[list[dict[str, Any]]] = mapped_column(JSON, default=list, nullable=False)
    packaging_json: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict, nullable=False)
    logistics_json: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict, nullable=False)
    selling_points_json: Mapped[list[str]] = mapped_column(JSON, default=list, nullable=False)
    desktop_description: Mapped[str] = mapped_column(
        Text, default="", server_default="", nullable=False
    )
    mobile_description: Mapped[str] = mapped_column(
        Text, default="", server_default="", nullable=False
    )
    status: Mapped[str] = mapped_column(
        String(16), default="DRAFT", server_default="DRAFT", nullable=False
    )
    platform_push_status: Mapped[str] = mapped_column(
        String(32), default="not_connected", server_default="not_connected", nullable=False
    )
    dianxiaomi_push_status: Mapped[str] = mapped_column(
        String(32), default="not_connected", server_default="not_connected", nullable=False
    )
    platform_push_result_json: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict, nullable=False)
    dianxiaomi_push_result_json: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict, nullable=False)

    # Legacy fields retained for backwards compatibility with commodity products
    optimized_title: Mapped[str | None] = mapped_column(String(1024))
    selling_points: Mapped[str | None] = mapped_column(Text)
    description: Mapped[str | None] = mapped_column(Text)
    faq: Mapped[str | None] = mapped_column(Text)
    material: Mapped[str | None] = mapped_column(String(16))
    filament_grams: Mapped[Decimal | None] = mapped_column(Numeric(10, 2))
    length_mm: Mapped[Decimal | None] = mapped_column(Numeric(10, 2))
    width_mm: Mapped[Decimal | None] = mapped_column(Numeric(10, 2))
    height_mm: Mapped[Decimal | None] = mapped_column(Numeric(10, 2))
    purchase_cost: Mapped[Decimal | None] = mapped_column(Numeric(12, 2))
    carton_name: Mapped[str | None] = mapped_column(String(64))
    shipment_weight_g: Mapped[Decimal | None] = mapped_column(Numeric(10, 2))

    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow, nullable=False
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow, onupdate=utcnow, nullable=False
    )


class ListingDianxiaomiHandoff(Base):
    __tablename__ = "listing_dianxiaomi_handoffs"
    __table_args__ = (
        CheckConstraint(
            "target IN ('collection_box', 'pending_draft')",
            name="ck_listing_dianxiaomi_handoffs_target",
        ),
        CheckConstraint(
            "status IN ('PENDING', 'CLAIMED', 'SUCCEEDED', 'FAILED', 'CANCELED')",
            name="ck_listing_dianxiaomi_handoffs_status",
        ),
        UniqueConstraint("idempotency_key", name="uq_listing_dianxiaomi_handoffs_idempotency"),
        Index("ix_listing_dianxiaomi_handoffs_status_created", "status", "created_at"),
        Index("ix_listing_dianxiaomi_handoffs_draft_created", "draft_id", "created_at"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    draft_id: Mapped[int] = mapped_column(
        ForeignKey("product_listing_drafts.id", ondelete="CASCADE"), nullable=False
    )
    target: Mapped[str] = mapped_column(String(32), default="collection_box", nullable=False)
    idempotency_key: Mapped[str] = mapped_column(String(64), nullable=False)
    payload_json: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False)
    status: Mapped[str] = mapped_column(String(32), default="PENDING", nullable=False)
    worker_id: Mapped[str | None] = mapped_column(String(128))
    external_id: Mapped[str | None] = mapped_column(String(128))
    error_message: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow, onupdate=utcnow, nullable=False
    )
    claimed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    lease_expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    draft: Mapped[ProductListingDraft] = relationship()


class OnlineListing(Base):
    """AliExpress managed-fulfillment products shown in the online listings board."""

    __tablename__ = "online_listings"
    __table_args__ = (
        CheckConstraint(
            "status IN ('SELLING', 'DELISTED', 'PENDING', 'AUDITING', 'REJECTED')",
            name="ck_online_listings_status",
        ),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    product_id: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    store_name: Mapped[str] = mapped_column(String(128), nullable=False, index=True)
    title: Mapped[str] = mapped_column(String(512), nullable=False)
    category_name: Mapped[str | None] = mapped_column(String(128))
    fulfillment_type: Mapped[str] = mapped_column(
        String(32), default="国内履约", server_default="国内履约", nullable=False
    )
    status: Mapped[str] = mapped_column(
        String(32), default="SELLING", server_default="SELLING", nullable=False, index=True
    )
    image_url: Mapped[str | None] = mapped_column(String(1024))
    variants_json: Mapped[list[dict[str, Any]]] = mapped_column(JSON, default=list, nullable=False)
    notes: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow, nullable=False
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow, onupdate=utcnow, nullable=False
    )


class ErpStock(Base):
    __tablename__ = "erp_stocks"
    __table_args__ = (
        UniqueConstraint("product_id", "sku", name="uq_erp_stock_product_sku"),
        CheckConstraint("on_hand >= 0", name="ck_erp_stock_on_hand_nonnegative"),
        CheckConstraint("reserved >= 0", name="ck_erp_stock_reserved_nonnegative"),
        CheckConstraint("incoming >= 0", name="ck_erp_stock_incoming_nonnegative"),
        CheckConstraint("reorder_threshold >= 0", name="ck_erp_stock_reorder_nonnegative"),
        Index("ix_erp_stocks_location", "location"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    product_id: Mapped[int] = mapped_column(
        ForeignKey("products.id", ondelete="CASCADE"), nullable=False, index=True
    )
    sku: Mapped[str] = mapped_column(String(128), nullable=False)
    specification: Mapped[str | None] = mapped_column(String(255))
    on_hand: Mapped[int] = mapped_column(Integer, default=0, server_default="0", nullable=False)
    reserved: Mapped[int] = mapped_column(Integer, default=0, server_default="0", nullable=False)
    incoming: Mapped[int] = mapped_column(Integer, default=0, server_default="0", nullable=False)
    reorder_threshold: Mapped[int] = mapped_column(
        Integer, default=5, server_default="5", nullable=False
    )
    location: Mapped[str | None] = mapped_column(String(64))
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow, onupdate=utcnow, nullable=False
    )


class ErpStockTransaction(Base):
    __tablename__ = "erp_stock_transactions"
    __table_args__ = (Index("ix_erp_stock_transactions_stock_created", "stock_id", "created_at"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    stock_id: Mapped[int] = mapped_column(
        ForeignKey("erp_stocks.id", ondelete="CASCADE"), nullable=False, index=True
    )
    transaction_type: Mapped[str] = mapped_column(String(32), nullable=False)
    quantity_change: Mapped[int] = mapped_column(Integer, nullable=False)
    quantity_before: Mapped[int] = mapped_column(Integer, nullable=False)
    quantity_after: Mapped[int] = mapped_column(Integer, nullable=False)
    remarks: Mapped[str] = mapped_column(String(500), nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow, nullable=False
    )


class ProductReview(Base):
    __tablename__ = "product_reviews"
    __table_args__ = (
        UniqueConstraint("product_id", "identity_hash", name="uq_product_review_identity"),
        Index("ix_product_reviews_product_date", "product_id", "review_date"),
        Index("ix_product_reviews_product_seen", "product_id", "first_seen_at"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    product_id: Mapped[int] = mapped_column(
        ForeignKey("products.id", ondelete="CASCADE"), nullable=False, index=True
    )
    platform_review_id: Mapped[str | None] = mapped_column(String(160))
    identity_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    review_text: Mapped[str] = mapped_column(Text, nullable=False)
    rating: Mapped[Decimal | None] = mapped_column(Numeric(3, 2))
    review_date: Mapped[date | None] = mapped_column(Date)
    country_region: Mapped[str | None] = mapped_column(String(128))
    variant: Mapped[str | None] = mapped_column(String(512))
    has_media: Mapped[bool | None] = mapped_column(Boolean)
    verified_purchase: Mapped[bool | None] = mapped_column(Boolean)
    first_seen_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    last_seen_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    raw_data: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)

    product: Mapped[Product] = relationship(back_populates="reviews")


class ReviewCollectionTask(Base):
    __tablename__ = "review_collection_tasks"
    __table_args__ = (
        CheckConstraint(
            "status IN ('PENDING', 'RUNNING', 'SUCCEEDED', 'PARTIAL', 'FAILED', 'NEEDS_VERIFICATION')",
            name="ck_review_collection_tasks_status",
        ),
        CheckConstraint("max_new_reviews BETWEEN 1 AND 100", name="ck_review_collection_tasks_limit"),
        Index("ix_review_collection_tasks_status_created", "status", "created_at"),
        Index("ix_review_collection_tasks_product_created", "product_id", "created_at"),
        Index(
            "uq_review_collection_active_product",
            "product_id",
            unique=True,
            sqlite_where=text("status IN ('PENDING', 'RUNNING', 'NEEDS_VERIFICATION')"),
            postgresql_where=text("status IN ('PENDING', 'RUNNING', 'NEEDS_VERIFICATION')"),
        ),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    product_id: Mapped[int] = mapped_column(
        ForeignKey("products.id", ondelete="CASCADE"), nullable=False, index=True
    )
    target_url: Mapped[str] = mapped_column(String(2048), nullable=False)
    status: Mapped[str] = mapped_column(String(32), default="PENDING", index=True)
    max_new_reviews: Mapped[int] = mapped_column(Integer, default=100)
    attempt_count: Mapped[int] = mapped_column(Integer, default=0)
    scanned_count: Mapped[int] = mapped_column(Integer, default=0)
    saved_count: Mapped[int] = mapped_column(Integer, default=0)
    worker_id: Mapped[str | None] = mapped_column(String(128))
    claimed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    lease_expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    error_type: Mapped[str | None] = mapped_column(String(128))
    error_message: Mapped[str | None] = mapped_column(Text)

    product: Mapped[Product] = relationship(back_populates="review_collection_tasks")


class StoreSnapshot(Base):
    __tablename__ = "store_snapshots"
    __table_args__ = (
        CheckConstraint(
            "parse_status IN ('success', 'partial', 'failed')",
            name="ck_store_snapshots_parse_status",
        ),
        Index("ix_store_snapshots_store_collected", "store_id", "collected_at"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    store_id: Mapped[int] = mapped_column(
        ForeignKey("stores.id", ondelete="CASCADE"), index=True
    )
    collected_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow, index=True
    )
    collector_name: Mapped[str] = mapped_column(String(64))
    collector_version: Mapped[str] = mapped_column(String(32))
    parse_status: Mapped[str] = mapped_column(String(16), index=True)
    candidate_count: Mapped[int] = mapped_column(Integer, default=0)
    source_http_status: Mapped[int | None] = mapped_column(Integer)
    raw_payload: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    raw_content: Mapped[str | None] = mapped_column(Text)
    error_type: Mapped[str | None] = mapped_column(String(128))
    error_message: Mapped[str | None] = mapped_column(Text)

    store: Mapped[Store] = relationship(back_populates="discovery_snapshots")


class ProductSnapshot(Base):
    __tablename__ = "product_snapshots"

    id: Mapped[int] = mapped_column(primary_key=True)
    product_id: Mapped[int] = mapped_column(
        ForeignKey("products.id", ondelete="CASCADE"), index=True
    )
    collected_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow, index=True
    )
    collector_name: Mapped[str] = mapped_column(String(64))
    collector_version: Mapped[str] = mapped_column(String(32))
    parse_status: Mapped[str] = mapped_column(String(16), index=True)
    cumulative_sold: Mapped[int | None] = mapped_column(Integer)
    price_amount: Mapped[Decimal | None] = mapped_column(Numeric(18, 4))
    price_currency: Mapped[str | None] = mapped_column(String(8))
    review_count: Mapped[int | None] = mapped_column(Integer)
    title: Mapped[str | None] = mapped_column(String(1024))
    source_http_status: Mapped[int | None] = mapped_column(Integer)
    raw_payload: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    raw_content: Mapped[str | None] = mapped_column(Text)
    error_type: Mapped[str | None] = mapped_column(String(128))
    error_message: Mapped[str | None] = mapped_column(Text)

    # Channel-neutral fields. Legacy fields remain for compatibility with the MVP.
    captured_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    sold_count: Mapped[int | None] = mapped_column(Integer)
    price: Mapped[Decimal | None] = mapped_column(Numeric(18, 4))
    rating: Mapped[Decimal | None] = mapped_column(Numeric(4, 2))
    source: Mapped[str] = mapped_column(String(32), default="AUTO")
    status: Mapped[str] = mapped_column(String(16), default="FAILED")
    raw_data: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)

    __table_args__ = (
        CheckConstraint(
            "parse_status IN ('success', 'partial', 'failed')",
            name="ck_product_snapshots_parse_status",
        ),
        CheckConstraint(
            "source IN ('AUTO', 'CHROME_EXTENSION', 'MANUAL', 'API')",
            name="ck_product_snapshots_source",
        ),
        CheckConstraint(
            "status IN ('VALID', 'SUSPECT', 'FAILED')",
            name="ck_product_snapshots_status",
        ),
        Index("ix_snapshots_product_collected", "product_id", "collected_at"),
        Index("ix_snapshots_product_captured", "product_id", "captured_at"),
    )

    product: Mapped[Product] = relationship(back_populates="snapshots")


class CollectionAttempt(Base):
    __tablename__ = "collection_attempts"
    __table_args__ = (
        CheckConstraint(
            "source IN ('AUTO', 'CHROME_EXTENSION', 'MANUAL', 'API')",
            name="ck_collection_attempts_source",
        ),
        CheckConstraint(
            "status IN ('VALID', 'SUSPECT', 'FAILED')",
            name="ck_collection_attempts_status",
        ),
        Index("ix_collection_attempts_product_attempted", "product_id", "attempted_at"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    product_id: Mapped[int] = mapped_column(
        ForeignKey("products.id", ondelete="CASCADE"), index=True
    )
    attempted_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    source: Mapped[str] = mapped_column(String(32), default="AUTO")
    status: Mapped[str] = mapped_column(String(16), default="FAILED")
    error_type: Mapped[str | None] = mapped_column(String(128))
    error_message: Mapped[str | None] = mapped_column(Text)
    snapshot_id: Mapped[int | None] = mapped_column(
        ForeignKey("product_snapshots.id", ondelete="SET NULL")
    )

    product: Mapped[Product] = relationship(back_populates="collection_attempts")
    snapshot: Mapped[ProductSnapshot | None] = relationship(foreign_keys=[snapshot_id])


class ManualCollectionTask(Base):
    __tablename__ = "manual_collection_tasks"
    __table_args__ = (
        UniqueConstraint("product_id", name="uq_manual_collection_task_product"),
        CheckConstraint(
            "status IN ('PENDING', 'COMPLETED')",
            name="ck_manual_collection_tasks_status",
        ),
        Index("ix_manual_collection_tasks_status", "status"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    product_id: Mapped[int] = mapped_column(
        ForeignKey("products.id", ondelete="CASCADE"), nullable=False
    )
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    reason: Mapped[str] = mapped_column(String(128))
    status: Mapped[str] = mapped_column(String(16), default="PENDING")
    last_attempt_id: Mapped[int | None] = mapped_column(
        ForeignKey("collection_attempts.id", ondelete="SET NULL")
    )
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

    product: Mapped[Product] = relationship(back_populates="manual_collection_tasks")
    last_attempt: Mapped[CollectionAttempt | None] = relationship(foreign_keys=[last_attempt_id])


class BrowserCollectionControl(Base):
    __tablename__ = "browser_collection_controls"
    __table_args__ = (CheckConstraint("id = 1", name="ck_browser_collection_controls_singleton"),)

    id: Mapped[int] = mapped_column(primary_key=True, default=1)
    selected_worker_id: Mapped[str | None] = mapped_column(String(128))
    selected_worker_label: Mapped[str | None] = mapped_column(String(128))
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow, onupdate=utcnow
    )


class BrowserCollectionWorker(Base):
    __tablename__ = "browser_collection_workers"

    worker_id: Mapped[str] = mapped_column(String(128), primary_key=True)
    label: Mapped[str] = mapped_column(String(128), nullable=False)
    display_label_override: Mapped[str | None] = mapped_column(String(128))
    extension_version: Mapped[str | None] = mapped_column(String(64))
    capabilities: Mapped[list[str]] = mapped_column(JSON, default=list, nullable=False)
    last_heartbeat_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)


browser_collection_run_helpers = Table(
    "browser_collection_run_helpers",
    Base.metadata,
    Column(
        "run_id",
        ForeignKey("browser_collection_runs.id", ondelete="CASCADE"),
        primary_key=True,
    ),
    Column(
        "worker_id",
        ForeignKey("browser_collection_workers.worker_id", ondelete="CASCADE"),
        primary_key=True,
    ),
)


class StorePoolResetBatch(Base):
    __tablename__ = "store_pool_reset_batches"
    __table_args__ = (
        CheckConstraint(
            "status IN ('PENDING', 'RUNNING', 'NEEDS_VERIFICATION', 'COMPLETED', 'PARTIAL', 'FAILED', 'CANCELLED')",
            name="ck_store_pool_reset_batches_status",
        ),
        Index("ix_store_pool_reset_batches_status_created", "status", "created_at"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    target_date: Mapped[date] = mapped_column(Date, nullable=False)
    window_start: Mapped[date] = mapped_column(Date, nullable=False)
    window_end: Mapped[date] = mapped_column(Date, nullable=False)
    status: Mapped[str] = mapped_column(String(32), default="PENDING", nullable=False)
    dispatch_enabled: Mapped[bool] = mapped_column(
        Boolean, default=False, server_default=text("false"), nullable=False
    )
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow, onupdate=utcnow
    )

    stores: Mapped[list[StorePoolResetStore]] = relationship(
        back_populates="batch", cascade="all, delete-orphan"
    )


class StorePoolResetStore(Base):
    __tablename__ = "store_pool_reset_stores"
    __table_args__ = (
        UniqueConstraint("batch_id", "store_id", name="uq_store_pool_reset_batch_store"),
        CheckConstraint(
            "status IN ('PENDING', 'RUNNING', 'NEEDS_VERIFICATION', 'SUCCEEDED', 'FAILED', 'SKIPPED', 'CANCELLED')",
            name="ck_store_pool_reset_stores_status",
        ),
        Index("ix_store_pool_reset_stores_batch_status", "batch_id", "status"),
        Index("ix_store_pool_reset_stores_lease", "status", "lease_expires_at"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    batch_id: Mapped[int] = mapped_column(
        ForeignKey("store_pool_reset_batches.id", ondelete="CASCADE"), nullable=False
    )
    store_id: Mapped[int | None] = mapped_column(
        ForeignKey("stores.id", ondelete="SET NULL")
    )
    platform_store_id: Mapped[str | None] = mapped_column(String(128))
    store_name: Mapped[str] = mapped_column(String(255), nullable=False)
    orders_url: Mapped[str] = mapped_column(String(2048), nullable=False)
    position: Mapped[int] = mapped_column(Integer, nullable=False)
    status: Mapped[str] = mapped_column(String(32), default="PENDING", nullable=False)
    scanned_candidate_count: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    scanned_page_count: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    page_attempt_count: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    next_page_url: Mapped[str | None] = mapped_column(String(2048))
    visited_page_urls: Mapped[list[str]] = mapped_column(JSON, default=list, nullable=False)
    staged_candidates: Mapped[list[dict[str, Any]]] = mapped_column(JSON, default=list, nullable=False)
    diagnostics: Mapped[list[dict[str, Any]]] = mapped_column(JSON, default=list, nullable=False)
    claimed_worker_id: Mapped[str | None] = mapped_column(String(128))
    claim_token: Mapped[str | None] = mapped_column(String(128))
    claimed_page_url: Mapped[str | None] = mapped_column(String(2048))
    lease_expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    last_accepted_claim_token: Mapped[str | None] = mapped_column(String(128))
    last_accepted_result_digest: Mapped[str | None] = mapped_column(String(64))
    error_type: Mapped[str | None] = mapped_column(String(128))
    error_message: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow, onupdate=utcnow
    )
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

    batch: Mapped[StorePoolResetBatch] = relationship(back_populates="stores")
    store: Mapped[Store | None] = relationship()


class BrowserCollectionRun(Base):
    __tablename__ = "browser_collection_runs"
    __table_args__ = (
        UniqueConstraint("target_date", name="uq_browser_collection_run_target_date"),
        CheckConstraint(
            "trigger IN ('SCHEDULED', 'MANUAL', 'CATCH_UP')",
            name="ck_browser_collection_runs_trigger",
        ),
        CheckConstraint(
            "status IN ('PENDING', 'RUNNING', 'NEEDS_VERIFICATION', 'PAUSED', 'COMPLETED', 'PARTIAL', 'FAILED')",
            name="ck_browser_collection_runs_status",
        ),
        CheckConstraint(
            "phase IN ('STORE_DISCOVERY', 'PRODUCT_COLLECTION', 'COMPLETED')",
            name="ck_browser_collection_runs_phase",
        ),
        Index("ix_browser_collection_runs_status", "status"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    target_date: Mapped[date] = mapped_column(Date, nullable=False)
    trigger: Mapped[str] = mapped_column(String(16), default="SCHEDULED")
    status: Mapped[str] = mapped_column(String(32), default="PENDING")
    phase: Mapped[str] = mapped_column(String(32), default="STORE_DISCOVERY")
    total_count: Mapped[int] = mapped_column(Integer, default=0)
    succeeded_count: Mapped[int] = mapped_column(Integer, default=0)
    partial_count: Mapped[int] = mapped_column(Integer, default=0)
    failed_count: Mapped[int] = mapped_column(Integer, default=0)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    last_heartbeat_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    paused_reason: Mapped[str | None] = mapped_column(String(128))
    dispatch_enabled: Mapped[bool] = mapped_column(
        Boolean, default=False, server_default=text("false"), nullable=False
    )
    primary_worker_id: Mapped[str | None] = mapped_column(
        ForeignKey("browser_collection_workers.worker_id")
    )

    items: Mapped[list[BrowserCollectionItem]] = relationship(
        back_populates="run", cascade="all, delete-orphan"
    )
    helper_workers: Mapped[list[BrowserCollectionWorker]] = relationship(
        secondary=browser_collection_run_helpers,
        order_by=BrowserCollectionWorker.worker_id,
    )


class BrowserCollectionItem(Base):
    __tablename__ = "browser_collection_items"
    __table_args__ = (
        UniqueConstraint("run_id", "target_key", name="uq_browser_collection_item_target"),
        CheckConstraint(
            "target_type IN ('STORE', 'PRODUCT')",
            name="ck_browser_collection_items_target_type",
        ),
        CheckConstraint(
            "status IN ('PENDING', 'RUNNING', 'SUCCEEDED', 'PARTIAL', 'FAILED', 'NEEDS_VERIFICATION', 'SKIPPED')",
            name="ck_browser_collection_items_status",
        ),
        Index("ix_browser_collection_items_run_status", "run_id", "status"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    run_id: Mapped[int] = mapped_column(
        ForeignKey("browser_collection_runs.id", ondelete="CASCADE"), nullable=False
    )
    target_type: Mapped[str] = mapped_column(String(16), nullable=False)
    target_key: Mapped[str] = mapped_column(String(160), nullable=False)
    store_id: Mapped[int | None] = mapped_column(
        ForeignKey("stores.id", ondelete="CASCADE"), index=True
    )
    product_id: Mapped[int | None] = mapped_column(
        ForeignKey("products.id", ondelete="CASCADE"), index=True
    )
    target_url: Mapped[str] = mapped_column(String(2048), nullable=False)
    position: Mapped[int] = mapped_column(Integer, nullable=False)
    status: Mapped[str] = mapped_column(String(32), default="PENDING")
    attempt_count: Mapped[int] = mapped_column(Integer, default=0)
    claimed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    lease_expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    claimed_worker_id: Mapped[str | None] = mapped_column(String(128))
    claim_token: Mapped[str | None] = mapped_column(String(128))
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    error_type: Mapped[str | None] = mapped_column(String(128))
    error_message: Mapped[str | None] = mapped_column(Text)
    identity_review_url: Mapped[str | None] = mapped_column(String(2048))
    identity_review_evidence: Mapped[dict[str, Any] | None] = mapped_column(JSON)
    snapshot_id: Mapped[int | None] = mapped_column(
        ForeignKey("product_snapshots.id", ondelete="SET NULL")
    )

    run: Mapped[BrowserCollectionRun] = relationship(back_populates="items")
    store: Mapped[Store | None] = relationship()
    product: Mapped[Product | None] = relationship()
    snapshot: Mapped[ProductSnapshot | None] = relationship()


class StoreUrlIdentity(Base):
    __tablename__ = "store_url_identities"
    __table_args__ = (
        UniqueConstraint("route_store_id", name="uq_store_url_identities_route_store_id"),
        UniqueConstraint(
            "normalized_page_identity",
            name="uq_store_url_identities_normalized_page_identity",
        ),
        Index("ix_store_url_identities_store_id", "store_id"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    store_id: Mapped[int] = mapped_column(
        ForeignKey("stores.id", ondelete="CASCADE"), nullable=False
    )
    route_store_id: Mapped[str] = mapped_column(String(128), nullable=False)
    normalized_page_identity: Mapped[str] = mapped_column(String(2048), nullable=False)
    first_observed_url: Mapped[str] = mapped_column(String(2048), nullable=False)
    evidence: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict, nullable=False)
    source_item_id: Mapped[int | None] = mapped_column(
        ForeignKey("browser_collection_items.id", ondelete="SET NULL")
    )
    approved_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow, nullable=False
    )


class DianxiaomiQueueControl(Base):
    __tablename__ = "dianxiaomi_queue_control"
    __table_args__ = (
        CheckConstraint("id = 1", name="ck_dianxiaomi_queue_control_singleton"),
    )

    id: Mapped[int] = mapped_column(primary_key=True, default=1)
    selected_worker_id: Mapped[str | None] = mapped_column(String(128))
    is_paused: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    paused_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    paused_reason: Mapped[str | None] = mapped_column(String(32))
    active_run_started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    last_heartbeat_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    worker_id: Mapped[str | None] = mapped_column(String(128))
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow, onupdate=utcnow
    )


class DianxiaomiHandoff(Base):
    __tablename__ = "dianxiaomi_handoffs"
    __table_args__ = (
        UniqueConstraint("batch_id", "product_id", name="uq_dianxiaomi_handoff_batch_product"),
        CheckConstraint(
            "status IN ('QUEUED', 'CLAIMED', 'OPENED', 'FILLED', 'COLLECTING', 'SUCCEEDED', 'FAILED', 'NEEDS_CONFIRMATION', 'CANCELED')",
            name="ck_dianxiaomi_handoffs_status",
        ),
        Index("ix_dianxiaomi_handoffs_status_requested", "status", "requested_at"),
        Index("ix_dianxiaomi_handoffs_batch", "batch_id"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    batch_id: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    product_id: Mapped[int] = mapped_column(
        ForeignKey("products.id", ondelete="CASCADE"), nullable=False
    )
    store_id: Mapped[int] = mapped_column(
        ForeignKey("stores.id", ondelete="CASCADE"), nullable=False, index=True
    )
    target_url: Mapped[str] = mapped_column(String(2048), nullable=False)
    status: Mapped[str] = mapped_column(String(32), default="QUEUED", index=True)
    requested_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    claimed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    opened_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    worker_id: Mapped[str | None] = mapped_column(String(128))
    error_type: Mapped[str | None] = mapped_column(String(128))
    error_message: Mapped[str | None] = mapped_column(Text)
    attempt_count: Mapped[int] = mapped_column(Integer, default=0, server_default="0", nullable=False)
    detail_json: Mapped[dict[str, Any] | None] = mapped_column(JSON)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow, onupdate=utcnow
    )

    product: Mapped[Product] = relationship()
    store: Mapped[Store] = relationship()


class SelectionQualificationRule(Base):
    __tablename__ = "selection_qualification_rules"
    __table_args__ = (
        CheckConstraint("id = 1", name="ck_selection_qualification_rules_singleton"),
    )

    id: Mapped[int] = mapped_column(primary_key=True, default=1)
    minimum_7d_increment_total: Mapped[int | None] = mapped_column(Integer)
    minimum_positive_days: Mapped[int | None] = mapped_column(Integer)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow, onupdate=utcnow, nullable=False
    )


class SelectionCandidate(Base):
    __tablename__ = "selection_candidates"

    id: Mapped[int] = mapped_column(primary_key=True)
    product_id: Mapped[int] = mapped_column(
        ForeignKey("products.id", ondelete="CASCADE"), unique=True, nullable=False
    )
    qualification_status: Mapped[str] = mapped_column(
        String(32), default="RULE_UNCONFIGURED", server_default="RULE_UNCONFIGURED", nullable=False
    )
    evidence_json: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict, nullable=False)
    evaluated_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    handoff_id: Mapped[int | None] = mapped_column(
        ForeignKey("dianxiaomi_handoffs.id", ondelete="SET NULL"), unique=True
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow, nullable=False
    )

    product: Mapped[Product] = relationship(back_populates="selection_candidate")
    handoff: Mapped[DianxiaomiHandoff | None] = relationship()
    provenance: Mapped[list[SelectionCandidateImport]] = relationship(
        back_populates="candidate", cascade="all, delete-orphan", order_by="SelectionCandidateImport.imported_at"
    )


class SelectionCandidateImport(Base):
    __tablename__ = "selection_candidate_imports"
    __table_args__ = (
        UniqueConstraint("candidate_id", "batch_id", name="uq_selection_candidate_batch"),
        Index("ix_selection_candidate_imports_batch", "batch_id"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    candidate_id: Mapped[int] = mapped_column(
        ForeignKey("selection_candidates.id", ondelete="CASCADE"), nullable=False
    )
    batch_id: Mapped[str] = mapped_column(String(128), nullable=False)
    source_candidate_id: Mapped[str | None] = mapped_column(String(128))
    submitted_url: Mapped[str] = mapped_column(String(2048), nullable=False)
    source_metadata: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict, nullable=False)
    imported_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow, nullable=False
    )

    candidate: Mapped[SelectionCandidate] = relationship(back_populates="provenance")


class ProductDailyMetric(Base):
    __tablename__ = "product_daily_metrics"
    __table_args__ = (
        UniqueConstraint("product_id", "metric_date", name="uq_product_metric_date"),
        Index("ix_product_metrics_date", "metric_date"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    product_id: Mapped[int] = mapped_column(
        ForeignKey("products.id", ondelete="CASCADE"), index=True
    )
    metric_date: Mapped[date] = mapped_column(Date)
    estimated_sales: Mapped[int | None] = mapped_column(Integer)
    is_estimable: Mapped[bool] = mapped_column(Boolean, default=False)
    reason: Mapped[str] = mapped_column(String(128))
    start_snapshot_id: Mapped[int | None] = mapped_column(
        ForeignKey("product_snapshots.id", ondelete="SET NULL")
    )
    end_snapshot_id: Mapped[int | None] = mapped_column(
        ForeignKey("product_snapshots.id", ondelete="SET NULL")
    )
    calculation_method: Mapped[str] = mapped_column(
        String(128), default="public_cumulative_sold_delta"
    )
    calculated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)

    product: Mapped[Product] = relationship(back_populates="daily_metrics")


class StoreDailyMetric(Base):
    __tablename__ = "store_daily_metrics"
    __table_args__ = (
        UniqueConstraint("store_id", "metric_date", name="uq_store_metric_date"),
        Index("ix_store_metrics_date", "metric_date"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    store_id: Mapped[int] = mapped_column(
        ForeignKey("stores.id", ondelete="CASCADE"), index=True
    )
    metric_date: Mapped[date] = mapped_column(Date)
    estimated_sales: Mapped[int] = mapped_column(Integer, default=0)
    estimable_products: Mapped[int] = mapped_column(Integer, default=0)
    unavailable_products: Mapped[int] = mapped_column(Integer, default=0)
    product_scope_count: Mapped[int] = mapped_column(Integer, default=0)
    calculation_method: Mapped[str] = mapped_column(
        String(128), default="sum_of_monitored_product_estimates"
    )
    calculated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)

    store: Mapped[Store] = relationship(back_populates="daily_metrics")


class PricingRuleVersion(Base):
    __tablename__ = "pricing_rule_versions"

    version: Mapped[str] = mapped_column(String(128), primary_key=True)
    source_sha256: Mapped[str] = mapped_column(String(64), nullable=False)
    source_sheet: Mapped[str] = mapped_column(String(255), nullable=False)
    rule_json: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow, nullable=False
    )

    records: Mapped[list[PricingRecord]] = relationship(back_populates="rule")


class PricingRecord(Base):
    __tablename__ = "pricing_records"
    __table_args__ = (
        CheckConstraint("status IN ('DRAFT', 'CONFIRMED')", name="ck_pricing_records_status"),
        Index("ix_pricing_records_created_at", "created_at"),
        Index("ix_pricing_records_product_id", "product_id"),
    )

    record_id: Mapped[str] = mapped_column(String(64), primary_key=True)
    product_id: Mapped[str | None] = mapped_column(String(64))
    product_name: Mapped[str | None] = mapped_column(String(300))
    sku: Mapped[str | None] = mapped_column(String(120))
    rule_version: Mapped[str] = mapped_column(
        ForeignKey("pricing_rule_versions.version", ondelete="RESTRICT"), nullable=False
    )
    input_json: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False)
    result_json: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False)
    final_price: Mapped[Decimal | None] = mapped_column(Numeric(12, 2))
    status: Mapped[str] = mapped_column(String(16), default="DRAFT", nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow, nullable=False
    )
    confirmed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

    rule: Mapped[PricingRuleVersion] = relationship(back_populates="records")


class Warehouse(Base):
    """A physical warehouse that owns stock records."""

    __tablename__ = "warehouses"
    __table_args__ = (UniqueConstraint("code", name="uq_warehouses_code"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    code: Mapped[str] = mapped_column(String(32), nullable=False)
    name: Mapped[str] = mapped_column(String(128), nullable=False)
    address: Mapped[str | None] = mapped_column(Text)
    owner_name: Mapped[str | None] = mapped_column(String(128))
    is_default: Mapped[bool] = mapped_column(
        Boolean, default=False, server_default=text("false"), nullable=False
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow, nullable=False
    )

    locations: Mapped[list[WarehouseLocation]] = relationship(back_populates="warehouse")
    stocks: Mapped[list[InventoryStock]] = relationship(back_populates="warehouse")
    transactions: Mapped[list[InventoryTransaction]] = relationship(back_populates="warehouse")
    purchasing_orders: Mapped[list[PurchasingOrder]] = relationship(
        back_populates="target_warehouse"
    )


class WarehouseLocation(Base):
    __tablename__ = "warehouse_locations"
    __table_args__ = (
        UniqueConstraint(
            "warehouse_id", "zone_name", "shelf_code", name="uq_warehouse_location_shelf"
        ),
        Index("ix_warehouse_locations_warehouse_zone", "warehouse_id", "zone_name"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    warehouse_id: Mapped[int] = mapped_column(
        ForeignKey("warehouses.id", ondelete="CASCADE"), nullable=False
    )
    zone_name: Mapped[str] = mapped_column(String(128), nullable=False)
    shelf_code: Mapped[str] = mapped_column(String(64), nullable=False)

    warehouse: Mapped[Warehouse] = relationship(back_populates="locations")
    stocks: Mapped[list[InventoryStock]] = relationship(back_populates="location")


class CommodityProduct(Base):
    """Canonical SKU and its manufacturing/shipping specifications."""

    __tablename__ = "commodity_products"
    __table_args__ = (
        UniqueConstraint("sku", name="uq_commodity_products_sku"),
        CheckConstraint(
            "product_type IN ('SINGLE', 'BUNDLE')", name="ck_commodity_products_type"
        ),
        CheckConstraint("cost_price >= 0", name="ck_commodity_products_cost_nonnegative"),
        CheckConstraint(
            "(length_mm IS NULL OR length_mm >= 0) AND "
            "(width_mm IS NULL OR width_mm >= 0) AND "
            "(height_mm IS NULL OR height_mm >= 0) AND "
            "(net_weight_g IS NULL OR net_weight_g >= 0) AND "
            "(sliced_weight_g IS NULL OR sliced_weight_g >= 0) AND "
            "(print_duration_minutes IS NULL OR print_duration_minutes >= 0) AND "
            "(suggested_shipping_weight_g IS NULL OR suggested_shipping_weight_g >= 0)",
            name="ck_commodity_products_spec_nonnegative",
        ),
        Index("ix_commodity_products_type", "product_type"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    sku: Mapped[str] = mapped_column(String(128), nullable=False)
    name_zh: Mapped[str] = mapped_column(String(255), nullable=False)
    name_en: Mapped[str | None] = mapped_column(String(255))
    product_type: Mapped[str] = mapped_column(
        String(16), default="SINGLE", server_default="SINGLE", nullable=False
    )
    cost_price: Mapped[Decimal] = mapped_column(
        Numeric(14, 4), default=Decimal("0"), server_default="0", nullable=False
    )
    length_mm: Mapped[Decimal | None] = mapped_column(Numeric(10, 2))
    width_mm: Mapped[Decimal | None] = mapped_column(Numeric(10, 2))
    height_mm: Mapped[Decimal | None] = mapped_column(Numeric(10, 2))
    net_weight_g: Mapped[Decimal | None] = mapped_column(Numeric(12, 3))
    filament_type: Mapped[str | None] = mapped_column(String(128))
    sliced_weight_g: Mapped[Decimal | None] = mapped_column(Numeric(12, 3))
    print_duration_minutes: Mapped[Decimal | None] = mapped_column(Numeric(12, 2))
    carton_model: Mapped[str | None] = mapped_column(String(128))
    suggested_shipping_weight_g: Mapped[Decimal | None] = mapped_column(Numeric(12, 3))
    nas_directory_unc: Mapped[str | None] = mapped_column(String(2048))
    model_3mf_filename: Mapped[str | None] = mapped_column(String(255))
    gallery_json: Mapped[list[str]] = mapped_column(JSON, default=list, nullable=False)
    source_channel: Mapped[str | None] = mapped_column(String(64))
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow, nullable=False
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow, onupdate=utcnow, nullable=False
    )

    stocks: Mapped[list[InventoryStock]] = relationship(back_populates="product")
    transactions: Mapped[list[InventoryTransaction]] = relationship(back_populates="product")
    purchasing_order_items: Mapped[list[PurchasingOrderItem]] = relationship(
        back_populates="product"
    )
    sales_order_items: Mapped[list[SalesOrderItem]] = relationship(
        back_populates="product"
    )


class InventoryStock(Base):
    """One aggregate stock row per SKU and warehouse."""

    __tablename__ = "inventory_stocks"
    __table_args__ = (
        UniqueConstraint("warehouse_id", "product_id", name="uq_inventory_stock_warehouse_sku"),
        CheckConstraint("total_quantity >= 0", name="ck_inventory_stock_total_nonnegative"),
        CheckConstraint("reserved_quantity >= 0", name="ck_inventory_stock_reserved_nonnegative"),
        CheckConstraint("available_quantity >= 0", name="ck_inventory_stock_available_nonnegative"),
        CheckConstraint("in_transit_quantity >= 0", name="ck_inventory_stock_transit_nonnegative"),
        CheckConstraint("safety_stock_min >= 0", name="ck_inventory_stock_safety_nonnegative"),
        CheckConstraint(
            "reserved_quantity <= total_quantity", name="ck_inventory_stock_reserved_lte_total"
        ),
        CheckConstraint(
            "available_quantity + reserved_quantity = total_quantity",
            name="ck_inventory_stock_available_balance",
        ),
        CheckConstraint(
            "safety_stock_max IS NULL OR safety_stock_max >= safety_stock_min",
            name="ck_inventory_stock_safety_bounds",
        ),
        Index("ix_inventory_stock_warehouse_available", "warehouse_id", "available_quantity"),
        Index("ix_inventory_stock_product", "product_id"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    warehouse_id: Mapped[int] = mapped_column(
        ForeignKey("warehouses.id", ondelete="RESTRICT"), nullable=False
    )
    product_id: Mapped[int] = mapped_column(
        ForeignKey("commodity_products.id", ondelete="RESTRICT"), nullable=False
    )
    location_id: Mapped[int | None] = mapped_column(
        ForeignKey("warehouse_locations.id", ondelete="SET NULL")
    )
    total_quantity: Mapped[int] = mapped_column(Integer, default=0, server_default="0", nullable=False)
    reserved_quantity: Mapped[int] = mapped_column(
        Integer, default=0, server_default="0", nullable=False
    )
    available_quantity: Mapped[int] = mapped_column(
        Integer, default=0, server_default="0", nullable=False
    )
    in_transit_quantity: Mapped[int] = mapped_column(
        Integer, default=0, server_default="0", nullable=False
    )
    safety_stock_min: Mapped[int] = mapped_column(
        Integer, default=0, server_default="0", nullable=False
    )
    safety_stock_max: Mapped[int | None] = mapped_column(Integer)
    remarks: Mapped[str] = mapped_column(
        String(512), default="", server_default="", nullable=False
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow, onupdate=utcnow, nullable=False
    )

    warehouse: Mapped[Warehouse] = relationship(back_populates="stocks")
    product: Mapped[CommodityProduct] = relationship(back_populates="stocks")
    location: Mapped[WarehouseLocation | None] = relationship(back_populates="stocks")


class InventoryTransaction(Base):
    __tablename__ = "inventory_transactions"
    __table_args__ = (
        CheckConstraint(
            "transaction_type IN ('3D打印入库', '采购入库', '订单出库', '报损', '盘点调整')",
            name="ck_inventory_transaction_type",
        ),
        CheckConstraint("quantity_change <> 0", name="ck_inventory_transaction_change_nonzero"),
        CheckConstraint("quantity_before >= 0", name="ck_inventory_transaction_before_nonnegative"),
        CheckConstraint("quantity_after >= 0", name="ck_inventory_transaction_after_nonnegative"),
        CheckConstraint(
            "quantity_after = quantity_before + quantity_change",
            name="ck_inventory_transaction_quantity_balance",
        ),
        Index("ix_inventory_transactions_product_created", "product_id", "created_at"),
        Index("ix_inventory_transactions_warehouse_created", "warehouse_id", "created_at"),
        Index("ix_inventory_transactions_reference", "reference_no"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    product_id: Mapped[int] = mapped_column(
        ForeignKey("commodity_products.id", ondelete="RESTRICT"), nullable=False
    )
    warehouse_id: Mapped[int] = mapped_column(
        ForeignKey("warehouses.id", ondelete="RESTRICT"), nullable=False
    )
    location_id: Mapped[int | None] = mapped_column(
        ForeignKey("warehouse_locations.id", ondelete="SET NULL")
    )
    transaction_type: Mapped[str] = mapped_column(String(24), nullable=False)
    quantity_change: Mapped[int] = mapped_column(Integer, nullable=False)
    quantity_before: Mapped[int] = mapped_column(Integer, nullable=False)
    quantity_after: Mapped[int] = mapped_column(Integer, nullable=False)
    unit_cost: Mapped[Decimal | None] = mapped_column(Numeric(14, 4))
    reference_no: Mapped[str | None] = mapped_column(String(128))
    remarks: Mapped[str | None] = mapped_column(Text)
    operator_name: Mapped[str | None] = mapped_column(String(128))
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow, nullable=False
    )

    product: Mapped[CommodityProduct] = relationship(back_populates="transactions")
    warehouse: Mapped[Warehouse] = relationship(back_populates="transactions")
    location: Mapped[WarehouseLocation | None] = relationship()


class PurchasingOrder(Base):
    """A supplier order tracked from draft through warehouse receipt."""

    __tablename__ = "purchasing_orders"
    __table_args__ = (
        UniqueConstraint("po_number", name="uq_purchasing_orders_po_number"),
        CheckConstraint(
            "status IN ('draft', 'ordered_unpaid', 'pending_arrival', "
            "'partially_received', 'completed', 'reconciled', 'cancelled')",
            name="ck_purchasing_orders_status",
        ),
        CheckConstraint("total_amount >= 0", name="ck_purchasing_orders_total_nonnegative"),
        CheckConstraint(
            "shipping_fee >= 0", name="ck_purchasing_orders_shipping_nonnegative"
        ),
        Index("ix_purchasing_orders_status_created", "status", "created_at"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    po_number: Mapped[str] = mapped_column(String(64), nullable=False)
    supplier_name: Mapped[str] = mapped_column(String(128), nullable=False)
    source_platform: Mapped[str] = mapped_column(
        String(32), default="1688", server_default="1688", nullable=False
    )
    target_warehouse_id: Mapped[int] = mapped_column(
        ForeignKey("warehouses.id", ondelete="RESTRICT"), nullable=False
    )
    status: Mapped[str] = mapped_column(
        String(32), default="draft", server_default="draft", nullable=False
    )
    total_amount: Mapped[Decimal] = mapped_column(
        Numeric(10, 2), default=Decimal("0"), server_default="0", nullable=False
    )
    shipping_fee: Mapped[Decimal] = mapped_column(
        Numeric(8, 2), default=Decimal("0"), server_default="0", nullable=False
    )
    external_order_id: Mapped[str | None] = mapped_column(String(64))
    ordered_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    reconciled_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    tracking_number: Mapped[str | None] = mapped_column(String(64))
    carrier_name: Mapped[str | None] = mapped_column(String(64))
    operator: Mapped[str | None] = mapped_column(String(64), default="AI_Bot")
    note: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow, nullable=False
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow, onupdate=utcnow, nullable=False
    )

    target_warehouse: Mapped[Warehouse] = relationship(back_populates="purchasing_orders")
    items: Mapped[list[PurchasingOrderItem]] = relationship(
        back_populates="purchasing_order",
        cascade="all, delete-orphan",
        order_by="PurchasingOrderItem.id",
    )
    audit_events: Mapped[list[ProcurementOrderAudit]] = relationship(
        back_populates="purchasing_order",
        cascade="all, delete-orphan",
        order_by="ProcurementOrderAudit.id",
    )


class PurchasingOrderItem(Base):
    """A product and supplier variant included in a purchasing order."""

    __tablename__ = "purchasing_order_items"
    __table_args__ = (
        UniqueConstraint("po_id", "product_id", name="uq_purchasing_order_item_product"),
        CheckConstraint(
            "quantity_ordered > 0", name="ck_purchasing_order_item_ordered_positive"
        ),
        CheckConstraint(
            "quantity_received >= 0", name="ck_purchasing_order_item_received_nonnegative"
        ),
        CheckConstraint(
            "quantity_received <= quantity_ordered",
            name="ck_purchasing_order_item_received_lte_ordered",
        ),
        CheckConstraint("unit_price >= 0", name="ck_purchasing_order_item_price_nonnegative"),
        Index("ix_purchasing_order_items_po", "po_id"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    po_id: Mapped[int] = mapped_column(
        ForeignKey("purchasing_orders.id", ondelete="CASCADE"), nullable=False
    )
    product_id: Mapped[int] = mapped_column(
        ForeignKey("commodity_products.id", ondelete="RESTRICT"), nullable=False
    )
    supplier_sku_title: Mapped[str | None] = mapped_column(String(255))
    supplier_product_url: Mapped[str | None] = mapped_column(String(2048))
    procurement_mapping_id: Mapped[int | None] = mapped_column(
        ForeignKey("procurement_sku_mappings.id", ondelete="SET NULL")
    )
    source_store_name: Mapped[str | None] = mapped_column(String(255))
    source_listing_product_id: Mapped[str | None] = mapped_column(String(128))
    source_platform_sku: Mapped[str | None] = mapped_column(String(128))
    source_variant_key: Mapped[str | None] = mapped_column(String(255))
    quantity_ordered: Mapped[int] = mapped_column(Integer, nullable=False)
    quantity_received: Mapped[int] = mapped_column(
        Integer, default=0, server_default="0", nullable=False
    )
    unit_price: Mapped[Decimal] = mapped_column(Numeric(10, 4), nullable=False)

    purchasing_order: Mapped[PurchasingOrder] = relationship(back_populates="items")
    product: Mapped[CommodityProduct] = relationship(back_populates="purchasing_order_items")
    procurement_mapping: Mapped[ProcurementSkuMapping | None] = relationship(
        back_populates="purchasing_order_items"
    )


class ProcurementSkuMapping(Base):
    """A supplier offer linked to one AliExpress SKU and canonical ERP product."""

    __tablename__ = "procurement_sku_mappings"
    __table_args__ = (
        UniqueConstraint(
            "store_name",
            "listing_product_id",
            "platform_sku",
            "variant_key",
            "source_offer_url",
            name="uq_procurement_mapping_source_offer",
        ),
        CheckConstraint("unit_price >= 0", name="ck_procurement_mapping_price_nonnegative"),
        CheckConstraint("moq > 0", name="ck_procurement_mapping_moq_positive"),
        CheckConstraint(
            "is_default = false OR is_active = true",
            name="ck_procurement_mapping_default_active",
        ),
        CheckConstraint(
            "length(trim(store_name)) > 0 AND length(trim(platform_sku)) > 0",
            name="ck_procurement_mapping_identity_nonempty",
        ),
        CheckConstraint(
            "length(trim(source_offer_url)) > 0",
            name="ck_procurement_mapping_offer_url_nonempty",
        ),
        Index("ix_procurement_mapping_product", "product_id"),
        Index(
            "uq_procurement_mapping_default_sku_store",
            "store_name",
            "platform_sku",
            unique=True,
            sqlite_where=text("is_default = 1"),
            postgresql_where=text("is_default = true"),
        ),
        Index(
            "ix_procurement_mapping_active_default",
            "is_active",
            "is_default",
        ),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    product_id: Mapped[int] = mapped_column(
        ForeignKey("commodity_products.id", ondelete="RESTRICT"), nullable=False
    )
    store_name: Mapped[str] = mapped_column(String(255), nullable=False)
    listing_product_id: Mapped[str] = mapped_column(
        String(128), default="", server_default="", nullable=False
    )
    platform_sku: Mapped[str] = mapped_column(String(128), nullable=False)
    variant_key: Mapped[str] = mapped_column(
        String(255), default="", server_default="", nullable=False
    )
    source_offer_id: Mapped[str | None] = mapped_column(String(128))
    source_offer_url: Mapped[str] = mapped_column(String(2048), nullable=False)
    source_item_title: Mapped[str] = mapped_column(
        String(512), default="", server_default="", nullable=False
    )
    spec_values: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict, nullable=False)
    unit_price: Mapped[Decimal] = mapped_column(Numeric(10, 4), nullable=False)
    currency: Mapped[str] = mapped_column(
        String(8), default="CNY", server_default="CNY", nullable=False
    )
    moq: Mapped[int] = mapped_column(Integer, default=1, server_default="1", nullable=False)
    supplier_name: Mapped[str] = mapped_column(String(255), nullable=False)
    wangwang: Mapped[str | None] = mapped_column(String(128))
    notes: Mapped[str | None] = mapped_column(Text)
    is_active: Mapped[bool] = mapped_column(
        Boolean, default=True, server_default=text("true"), nullable=False
    )
    is_default: Mapped[bool] = mapped_column(
        Boolean, default=False, server_default=text("false"), nullable=False
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow, nullable=False
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow, onupdate=utcnow, nullable=False
    )

    product: Mapped[CommodityProduct] = relationship()
    purchasing_order_items: Mapped[list[PurchasingOrderItem]] = relationship(
        back_populates="procurement_mapping"
    )


class ProcurementOrderAudit(Base):
    """Idempotency and status history for manually recorded supplier orders."""

    __tablename__ = "procurement_order_audits"
    __table_args__ = (
        UniqueConstraint("po_id", "event_key", name="uq_procurement_order_audit_event"),
        Index("ix_procurement_order_audits_po_created", "po_id", "created_at"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    po_id: Mapped[int] = mapped_column(
        ForeignKey("purchasing_orders.id", ondelete="CASCADE"), nullable=False
    )
    event_key: Mapped[str] = mapped_column(String(160), nullable=False)
    event_type: Mapped[str] = mapped_column(String(32), nullable=False)
    from_status: Mapped[str | None] = mapped_column(String(32))
    to_status: Mapped[str] = mapped_column(String(32), nullable=False)
    payload_json: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict, nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow, nullable=False
    )

    purchasing_order: Mapped[PurchasingOrder] = relationship(back_populates="audit_events")


class SalesOrder(Base):
    """An AliExpress managed order, including JIT and retail orders."""

    __tablename__ = "sales_orders"
    __table_args__ = (
        CheckConstraint(
            "order_type IN ('JIT', '备货', '零售')", name="ck_sales_orders_order_type"
        ),
        CheckConstraint(
            "status IN ('PENDING_SHIP', 'SHIPPED', 'IN_TRANSIT', 'DELIVERED', 'CANCELED')",
            name="ck_sales_orders_status",
        ),
        Index("ix_sales_orders_order_no", "order_no", unique=True),
        Index("ix_sales_orders_store_status_created", "store_name", "status", "created_at"),
        Index("ix_sales_orders_order_type", "order_type"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    order_no: Mapped[str] = mapped_column(String(128), nullable=False)
    store_name: Mapped[str] = mapped_column(String(255), nullable=False, default="")
    order_type: Mapped[str] = mapped_column(
        String(16), default="JIT", server_default="JIT", nullable=False
    )
    status: Mapped[str] = mapped_column(
        String(24), default="PENDING_SHIP", server_default="PENDING_SHIP", nullable=False
    )
    tracking_number: Mapped[str | None] = mapped_column(String(128))
    deadline_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    shipped_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow, nullable=False
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow, onupdate=utcnow, nullable=False
    )

    items: Mapped[list[SalesOrderItem]] = relationship(
        back_populates="order",
        cascade="all, delete-orphan",
        order_by="SalesOrderItem.id",
    )


class SalesOrderItem(Base):
    """A SKU line with a snapshot of supply and accounting costs."""

    __tablename__ = "sales_order_items"
    __table_args__ = (
        CheckConstraint("quantity > 0", name="ck_sales_order_items_quantity_positive"),
        CheckConstraint("supply_price >= 0", name="ck_sales_order_items_supply_nonnegative"),
        CheckConstraint("cost_price >= 0", name="ck_sales_order_items_cost_nonnegative"),
        Index("ix_sales_order_items_order_id", "order_id"),
        Index("ix_sales_order_items_sku", "sku"),
        Index("ix_sales_order_items_product_id", "product_id"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    order_id: Mapped[int] = mapped_column(
        ForeignKey("sales_orders.id", ondelete="CASCADE"), nullable=False
    )
    product_id: Mapped[int | None] = mapped_column(
        ForeignKey("commodity_products.id", ondelete="SET NULL")
    )
    sku: Mapped[str] = mapped_column(String(128), default="", nullable=False)
    product_title: Mapped[str] = mapped_column(String(512), default="", nullable=False)
    image_url: Mapped[str | None] = mapped_column(String(2048))
    quantity: Mapped[int] = mapped_column(Integer, nullable=False)
    supply_price: Mapped[Decimal] = mapped_column(
        Numeric(10, 4), default=Decimal("0"), server_default="0", nullable=False
    )
    cost_price: Mapped[Decimal] = mapped_column(
        Numeric(10, 4), server_default="0", nullable=False
    )
    total_supply_amount: Mapped[Decimal] = mapped_column(
        Numeric(10, 4), default=Decimal("0"), server_default="0", nullable=False
    )
    total_cost_amount: Mapped[Decimal] = mapped_column(
        Numeric(10, 4), default=Decimal("0"), server_default="0", nullable=False
    )
    estimated_gross_profit: Mapped[Decimal] = mapped_column(
        Numeric(10, 4), default=Decimal("0"), server_default="0", nullable=False
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow, nullable=False
    )

    order: Mapped[SalesOrder] = relationship(back_populates="items")
    product: Mapped[CommodityProduct | None] = relationship(
        back_populates="sales_order_items"
    )


def _calculate_sales_order_item_totals(item: SalesOrderItem, connection=None) -> None:
    quantity = int(item.quantity or 0)
    supply_price = Decimal(str(item.supply_price or 0))
    if item.cost_price is None:
        inherited_cost = item.product.cost_price if item.product is not None else None
        if inherited_cost is None and item.product_id is not None and connection is not None:
            inherited_cost = connection.execute(
                select(CommodityProduct.cost_price).where(
                    CommodityProduct.id == item.product_id
                )
            ).scalar_one_or_none()
        item.cost_price = inherited_cost if inherited_cost is not None else Decimal("0")
    cost_price = Decimal(str(item.cost_price or 0))
    item.total_supply_amount = supply_price * quantity
    item.total_cost_amount = cost_price * quantity
    item.estimated_gross_profit = item.total_supply_amount - item.total_cost_amount


@event.listens_for(SalesOrderItem, "before_insert")
@event.listens_for(SalesOrderItem, "before_update")
def _set_sales_order_item_totals(_mapper, connection, target: SalesOrderItem) -> None:
    _calculate_sales_order_item_totals(target, connection)
