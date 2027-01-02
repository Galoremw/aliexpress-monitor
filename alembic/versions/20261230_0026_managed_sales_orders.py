"""Add GSP managed sales orders, lines, and session health metadata."""

from collections.abc import Sequence

from alembic import op
import sqlalchemy as sa


revision: str = "20261230_0026"
down_revision: str | None = "20261230_0025"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "managed_sales_orders",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("order_number", sa.String(128), nullable=False),
        sa.Column("order_type", sa.String(24), nullable=False),
        sa.Column("platform_created_at", sa.DateTime(timezone=True)),
        sa.Column("fulfillment_deadline_at", sa.DateTime(timezone=True)),
        sa.Column("fulfillment_deadline_text", sa.String(128)),
        sa.Column("store_name", sa.String(255)),
        sa.Column("fulfillment_status", sa.String(128)),
        sa.Column("source_url", sa.String(2048), nullable=False),
        sa.Column("source_payload", sa.JSON(), server_default=sa.text("'{}'"), nullable=False),
        sa.Column("last_synced_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.UniqueConstraint("order_type", "order_number", name="uq_managed_sales_order_type_number"),
        sa.CheckConstraint("order_type IN ('jit', 'purchase')", name="ck_managed_sales_orders_type"),
    )
    op.create_index("ix_managed_sales_orders_created", "managed_sales_orders", ["platform_created_at"])
    op.create_index(
        "ix_managed_sales_orders_status_deadline",
        "managed_sales_orders",
        ["fulfillment_status", "fulfillment_deadline_at"],
    )
    op.create_table(
        "managed_sales_order_items",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("order_id", sa.Integer(), nullable=False),
        sa.Column("item_key", sa.String(192), nullable=False),
        sa.Column("external_item_id", sa.String(128)),
        sa.Column("merchant_sku", sa.String(128)),
        sa.Column("item_title", sa.String(512)),
        sa.Column("unit_supply_price", sa.Numeric(14, 4)),
        sa.Column("quantity", sa.Integer(), nullable=False),
        sa.Column("fulfillment_status", sa.String(128)),
        sa.Column("unit_cost", sa.Numeric(14, 4)),
        sa.Column("unit_gross_profit", sa.Numeric(14, 4)),
        sa.Column("gross_profit", sa.Numeric(14, 4)),
        sa.Column("gross_margin_rate", sa.Numeric(9, 4)),
        sa.Column("source_payload", sa.JSON(), server_default=sa.text("'{}'"), nullable=False),
        sa.Column("last_synced_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.ForeignKeyConstraint(["order_id"], ["managed_sales_orders.id"], ondelete="CASCADE"),
        sa.UniqueConstraint("order_id", "item_key", name="uq_managed_sales_order_item_key"),
        sa.CheckConstraint("quantity > 0", name="ck_managed_sales_order_item_quantity_positive"),
    )
    op.create_index("ix_managed_sales_order_items_sku", "managed_sales_order_items", ["merchant_sku"])
    op.create_table(
        "managed_orders_sync_state",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("session_status", sa.String(24), server_default="unknown", nullable=False),
        sa.Column("source_url", sa.String(2048)),
        sa.Column("last_sync_at", sa.DateTime(timezone=True)),
        sa.Column("last_error", sa.String(1000)),
        sa.Column("last_order_count", sa.Integer(), server_default="0", nullable=False),
        sa.Column("last_item_count", sa.Integer(), server_default="0", nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.CheckConstraint("id = 1", name="ck_managed_orders_sync_state_singleton"),
    )


def downgrade() -> None:
    op.drop_table("managed_orders_sync_state")
    op.drop_index("ix_managed_sales_order_items_sku", table_name="managed_sales_order_items")
    op.drop_table("managed_sales_order_items")
    op.drop_index("ix_managed_sales_orders_status_deadline", table_name="managed_sales_orders")
    op.drop_index("ix_managed_sales_orders_created", table_name="managed_sales_orders")
    op.drop_table("managed_sales_orders")
