"""Add 1688 purchasing orders and line items."""

from collections.abc import Sequence

from alembic import op
import sqlalchemy as sa


revision: str = "20261229_0024"
down_revision: str | None = "20261229_0023"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "purchasing_orders",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("po_number", sa.String(length=64), nullable=False),
        sa.Column("supplier_name", sa.String(length=128), nullable=False),
        sa.Column("source_platform", sa.String(length=32), server_default="1688", nullable=False),
        sa.Column("target_warehouse_id", sa.Integer(), nullable=False),
        sa.Column("status", sa.String(length=32), server_default="draft", nullable=False),
        sa.Column("total_amount", sa.Numeric(10, 2), server_default="0", nullable=False),
        sa.Column("shipping_fee", sa.Numeric(8, 2), server_default="0", nullable=False),
        sa.Column("external_order_id", sa.String(length=64)),
        sa.Column("tracking_number", sa.String(length=64)),
        sa.Column("carrier_name", sa.String(length=64)),
        sa.Column("operator", sa.String(length=64)),
        sa.Column("note", sa.Text()),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(
            ["target_warehouse_id"], ["warehouses.id"], ondelete="RESTRICT"
        ),
        sa.UniqueConstraint("po_number", name="uq_purchasing_orders_po_number"),
        sa.CheckConstraint(
            "status IN ('draft', 'ordered_unpaid', 'pending_arrival', "
            "'partially_received', 'completed', 'cancelled')",
            name="ck_purchasing_orders_status",
        ),
        sa.CheckConstraint("total_amount >= 0", name="ck_purchasing_orders_total_nonnegative"),
        sa.CheckConstraint(
            "shipping_fee >= 0", name="ck_purchasing_orders_shipping_nonnegative"
        ),
    )
    op.create_index(
        "ix_purchasing_orders_status_created",
        "purchasing_orders",
        ["status", "created_at"],
    )
    op.create_table(
        "purchasing_order_items",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("po_id", sa.Integer(), nullable=False),
        sa.Column("product_id", sa.Integer(), nullable=False),
        sa.Column("supplier_sku_title", sa.String(length=255)),
        sa.Column("supplier_product_url", sa.String(length=512)),
        sa.Column("quantity_ordered", sa.Integer(), nullable=False),
        sa.Column("quantity_received", sa.Integer(), server_default="0", nullable=False),
        sa.Column("unit_price", sa.Numeric(10, 4), nullable=False),
        sa.ForeignKeyConstraint(["po_id"], ["purchasing_orders.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(
            ["product_id"], ["commodity_products.id"], ondelete="RESTRICT"
        ),
        sa.UniqueConstraint("po_id", "product_id", name="uq_purchasing_order_item_product"),
        sa.CheckConstraint(
            "quantity_ordered > 0", name="ck_purchasing_order_item_ordered_positive"
        ),
        sa.CheckConstraint(
            "quantity_received >= 0", name="ck_purchasing_order_item_received_nonnegative"
        ),
        sa.CheckConstraint(
            "quantity_received <= quantity_ordered",
            name="ck_purchasing_order_item_received_lte_ordered",
        ),
        sa.CheckConstraint("unit_price >= 0", name="ck_purchasing_order_item_price_nonnegative"),
    )
    op.create_index("ix_purchasing_order_items_po", "purchasing_order_items", ["po_id"])


def downgrade() -> None:
    op.drop_index("ix_purchasing_order_items_po", table_name="purchasing_order_items")
    op.drop_table("purchasing_order_items")
    op.drop_index("ix_purchasing_orders_status_created", table_name="purchasing_orders")
    op.drop_table("purchasing_orders")
