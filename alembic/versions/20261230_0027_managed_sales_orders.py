"""Add AliExpress managed sales orders and financial line items."""

from collections.abc import Sequence

from alembic import op
import sqlalchemy as sa


revision: str = "20261230_0027"
down_revision: str | None = "20261230_0026"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "sales_orders",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("order_no", sa.String(length=128), nullable=False),
        sa.Column("store_name", sa.String(length=255), nullable=False),
        sa.Column("order_type", sa.String(length=16), server_default="JIT", nullable=False),
        sa.Column(
            "status", sa.String(length=24), server_default="PENDING_SHIP", nullable=False
        ),
        sa.Column("tracking_number", sa.String(length=128), nullable=True),
        sa.Column("deadline_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("shipped_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint(
            "order_type IN ('JIT', '备货', '零售')", name="ck_sales_orders_order_type"
        ),
        sa.CheckConstraint(
            "status IN ('PENDING_SHIP', 'SHIPPED', 'IN_TRANSIT', 'DELIVERED', 'CANCELED')",
            name="ck_sales_orders_status",
        ),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_sales_orders_order_no", "sales_orders", ["order_no"], unique=True)
    op.create_index(
        "ix_sales_orders_store_status_created",
        "sales_orders",
        ["store_name", "status", "created_at"],
    )
    op.create_index("ix_sales_orders_order_type", "sales_orders", ["order_type"])

    op.create_table(
        "sales_order_items",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("order_id", sa.Integer(), nullable=False),
        sa.Column("product_id", sa.Integer(), nullable=True),
        sa.Column("sku", sa.String(length=128), nullable=False),
        sa.Column("product_title", sa.String(length=512), nullable=False),
        sa.Column("image_url", sa.String(length=2048), nullable=True),
        sa.Column("quantity", sa.Integer(), nullable=False),
        sa.Column("supply_price", sa.Numeric(10, 4), server_default="0", nullable=False),
        sa.Column("cost_price", sa.Numeric(10, 4), server_default="0", nullable=False),
        sa.Column(
            "total_supply_amount", sa.Numeric(10, 4), server_default="0", nullable=False
        ),
        sa.Column("total_cost_amount", sa.Numeric(10, 4), server_default="0", nullable=False),
        sa.Column(
            "estimated_gross_profit", sa.Numeric(10, 4), server_default="0", nullable=False
        ),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint("quantity > 0", name="ck_sales_order_items_quantity_positive"),
        sa.CheckConstraint(
            "supply_price >= 0", name="ck_sales_order_items_supply_nonnegative"
        ),
        sa.CheckConstraint("cost_price >= 0", name="ck_sales_order_items_cost_nonnegative"),
        sa.ForeignKeyConstraint(["order_id"], ["sales_orders.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(
            ["product_id"], ["commodity_products.id"], ondelete="SET NULL"
        ),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_sales_order_items_order_id", "sales_order_items", ["order_id"])
    op.create_index("ix_sales_order_items_sku", "sales_order_items", ["sku"])
    op.create_index("ix_sales_order_items_product_id", "sales_order_items", ["product_id"])


def downgrade() -> None:
    op.drop_index("ix_sales_order_items_product_id", table_name="sales_order_items")
    op.drop_index("ix_sales_order_items_sku", table_name="sales_order_items")
    op.drop_index("ix_sales_order_items_order_id", table_name="sales_order_items")
    op.drop_table("sales_order_items")
    op.drop_index("ix_sales_orders_order_type", table_name="sales_orders")
    op.drop_index("ix_sales_orders_store_status_created", table_name="sales_orders")
    op.drop_index("ix_sales_orders_order_no", table_name="sales_orders")
    op.drop_table("sales_orders")
