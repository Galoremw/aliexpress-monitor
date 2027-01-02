"""Add GSP sync metadata to the canonical ERP sales orders."""

from collections.abc import Sequence

from alembic import op
import sqlalchemy as sa


revision: str = "20270102_0032"
down_revision: str | None = "20261231_0029"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column("sales_orders", sa.Column("fulfillment_status", sa.String(length=128), nullable=True))
    op.add_column(
        "sales_order_items",
        sa.Column("supply_price_known", sa.Boolean(), server_default=sa.true(), nullable=False),
    )
    op.create_table(
        "managed_orders_sync_state",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("session_status", sa.String(length=24), server_default="unknown", nullable=False),
        sa.Column("source_url", sa.String(length=2048), nullable=True),
        sa.Column("last_sync_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("last_error", sa.String(length=1000), nullable=True),
        sa.Column("last_order_count", sa.Integer(), server_default="0", nullable=False),
        sa.Column("last_item_count", sa.Integer(), server_default="0", nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.CheckConstraint("id = 1", name="ck_managed_orders_sync_state_singleton"),
        sa.PrimaryKeyConstraint("id"),
    )


def downgrade() -> None:
    op.drop_table("managed_orders_sync_state")
    op.drop_column("sales_order_items", "supply_price_known")
    op.drop_column("sales_orders", "fulfillment_status")
