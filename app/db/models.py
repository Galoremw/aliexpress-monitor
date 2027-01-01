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
    String,
    Table,
    Text,
    UniqueConstraint,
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


class ProductListingDraft(Base):
    """A channel-ready product listing draft saved by the local workbench."""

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
    platform: Mapped[str] = mapped_column(String(32), default="aliexpress", nullable=False)
    store_name: Mapped[str] = mapped_column(String(255), default="", nullable=False)
    sku_config_json: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict, nullable=False)
    title: Mapped[str] = mapped_column(String(512), default="", nullable=False)
    category_path: Mapped[str] = mapped_column(String(512), default="", nullable=False)
    attributes_json: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict, nullable=False)
    variants_json: Mapped[list[dict[str, Any]]] = mapped_column(JSON, default=list, nullable=False)
    images_json: Mapped[list[dict[str, Any]]] = mapped_column(JSON, default=list, nullable=False)
    packaging_json: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict, nullable=False)
    logistics_json: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict, nullable=False)
    selling_points_json: Mapped[list[str]] = mapped_column(JSON, default=list, nullable=False)
    desktop_description: Mapped[str] = mapped_column(Text, default="", nullable=False)
    mobile_description: Mapped[str] = mapped_column(Text, default="", nullable=False)
    status: Mapped[str] = mapped_column(String(16), default="DRAFT", nullable=False)
    platform_push_status: Mapped[str] = mapped_column(
        String(32), default="not_connected", nullable=False
    )
    dianxiaomi_push_status: Mapped[str] = mapped_column(
        String(32), default="not_connected", nullable=False
    )
    platform_push_result_json: Mapped[dict[str, Any]] = mapped_column(
        JSON, default=dict, nullable=False
    )
    dianxiaomi_push_result_json: Mapped[dict[str, Any]] = mapped_column(
        JSON, default=dict, nullable=False
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow, nullable=False
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow, onupdate=utcnow, nullable=False
    )
    dianxiaomi_handoffs: Mapped[list["ListingDianxiaomiHandoff"]] = relationship(
        back_populates="draft", cascade="all, delete-orphan"
    )


class ListingDianxiaomiHandoff(Base):
    """A saved-only listing task queued for a Dianxiaomi-capable browser worker."""

    __tablename__ = "listing_dianxiaomi_handoffs"
    __table_args__ = (
        UniqueConstraint("idempotency_key", name="uq_listing_dianxiaomi_handoffs_idempotency"),
        CheckConstraint(
            "target IN ('collection_box', 'pending_draft')",
            name="ck_listing_dianxiaomi_handoffs_target",
        ),
        CheckConstraint(
            "status IN ('PENDING', 'CLAIMED', 'SUCCEEDED', 'FAILED', 'CANCELED')",
            name="ck_listing_dianxiaomi_handoffs_status",
        ),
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
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow, nullable=False
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow, onupdate=utcnow, nullable=False
    )
    claimed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    lease_expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

    draft: Mapped[ProductListingDraft] = relationship(back_populates="dianxiaomi_handoffs")
