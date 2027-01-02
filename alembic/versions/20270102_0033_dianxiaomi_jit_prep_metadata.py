"""Store Dianxiaomi JIT preparation and warehouse metadata on sales orders."""

from collections.abc import Sequence

from alembic import op
import sqlalchemy as sa


revision: str = "20270102_0033"
down_revision: str | None = "20270102_0032"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column("sales_orders", sa.Column("shipping_order_no", sa.String(length=128), nullable=True))
    op.add_column("sales_orders", sa.Column("receiving_warehouse", sa.String(length=255), nullable=True))
    op.add_column("sales_orders", sa.Column("shipping_warehouse", sa.String(length=255), nullable=True))
    op.add_column("sales_orders", sa.Column("estimated_ship_at", sa.DateTime(timezone=True), nullable=True))


def downgrade() -> None:
    op.drop_column("sales_orders", "estimated_ship_at")
    op.drop_column("sales_orders", "shipping_warehouse")
    op.drop_column("sales_orders", "receiving_warehouse")
    op.drop_column("sales_orders", "shipping_order_no")
