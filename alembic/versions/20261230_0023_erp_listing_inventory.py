"""Add locally reviewed listing drafts and ERP stock records."""

from collections.abc import Sequence

from alembic import op
import sqlalchemy as sa


revision: str = "20261230_0023"
down_revision: str | None = "20261229_0024"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "product_listing_drafts",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("product_id", sa.Integer(), nullable=False),
        sa.Column("optimized_title", sa.String(length=1024), nullable=True),
        sa.Column("selling_points", sa.Text(), nullable=True),
        sa.Column("description", sa.Text(), nullable=True),
        sa.Column("faq", sa.Text(), nullable=True),
        sa.Column("material", sa.String(length=16), nullable=True),
        sa.Column("filament_grams", sa.Numeric(10, 2), nullable=True),
        sa.Column("length_mm", sa.Numeric(10, 2), nullable=True),
        sa.Column("width_mm", sa.Numeric(10, 2), nullable=True),
        sa.Column("height_mm", sa.Numeric(10, 2), nullable=True),
        sa.Column("purchase_cost", sa.Numeric(12, 2), nullable=True),
        sa.Column("carton_name", sa.String(length=64), nullable=True),
        sa.Column("shipment_weight_g", sa.Numeric(10, 2), nullable=True),
        sa.Column("status", sa.String(length=16), server_default="DRAFT", nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["product_id"], ["products.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("product_id"),
    )
    op.create_table(
        "erp_stocks",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("product_id", sa.Integer(), nullable=False),
        sa.Column("sku", sa.String(length=128), nullable=False),
        sa.Column("specification", sa.String(length=255), nullable=True),
        sa.Column("on_hand", sa.Integer(), server_default="0", nullable=False),
        sa.Column("reserved", sa.Integer(), server_default="0", nullable=False),
        sa.Column("incoming", sa.Integer(), server_default="0", nullable=False),
        sa.Column("reorder_threshold", sa.Integer(), server_default="5", nullable=False),
        sa.Column("location", sa.String(length=64), nullable=True),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint("on_hand >= 0", name="ck_erp_stock_on_hand_nonnegative"),
        sa.CheckConstraint("reserved >= 0", name="ck_erp_stock_reserved_nonnegative"),
        sa.CheckConstraint("incoming >= 0", name="ck_erp_stock_incoming_nonnegative"),
        sa.CheckConstraint("reorder_threshold >= 0", name="ck_erp_stock_reorder_nonnegative"),
        sa.ForeignKeyConstraint(["product_id"], ["products.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("product_id", "sku", name="uq_erp_stock_product_sku"),
    )
    op.create_index("ix_erp_stocks_product_id", "erp_stocks", ["product_id"])
    op.create_index("ix_erp_stocks_location", "erp_stocks", ["location"])
    op.create_table(
        "erp_stock_transactions",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("stock_id", sa.Integer(), nullable=False),
        sa.Column("transaction_type", sa.String(length=32), nullable=False),
        sa.Column("quantity_change", sa.Integer(), nullable=False),
        sa.Column("quantity_before", sa.Integer(), nullable=False),
        sa.Column("quantity_after", sa.Integer(), nullable=False),
        sa.Column("remarks", sa.String(length=500), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["stock_id"], ["erp_stocks.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_erp_stock_transactions_stock_id", "erp_stock_transactions", ["stock_id"])
    op.create_index(
        "ix_erp_stock_transactions_stock_created",
        "erp_stock_transactions",
        ["stock_id", "created_at"],
    )


def downgrade() -> None:
    op.drop_index("ix_erp_stock_transactions_stock_created", table_name="erp_stock_transactions")
    op.drop_index("ix_erp_stock_transactions_stock_id", table_name="erp_stock_transactions")
    op.drop_table("erp_stock_transactions")
    op.drop_index("ix_erp_stocks_location", table_name="erp_stocks")
    op.drop_index("ix_erp_stocks_product_id", table_name="erp_stocks")
    op.drop_table("erp_stocks")
    op.drop_table("product_listing_drafts")
