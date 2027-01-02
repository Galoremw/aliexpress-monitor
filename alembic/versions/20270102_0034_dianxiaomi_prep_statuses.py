"""Preserve Dianxiaomi JIT preparation-order statuses without conflation."""

from collections.abc import Sequence

from alembic import op
import sqlalchemy as sa


revision: str = "20270102_0034"
down_revision: str | None = "20270102_0033"
branch_labels: str | Sequence[str] | None = None
depends_on: str | None = None

_NEW_STATUS_CHECK = (
    "status IN ('PENDING_ACCEPTANCE', 'PENDING_SHIP', 'SHIPPED', 'IN_TRANSIT', "
    "'WAITING_RECEIPT', 'PARTIALLY_RECEIVED', 'DELIVERED', 'COMPLETED', 'CANCELED', 'TERMINATED')"
)
_OLD_STATUS_CHECK = "status IN ('PENDING_SHIP', 'SHIPPED', 'IN_TRANSIT', 'DELIVERED', 'CANCELED')"


def upgrade() -> None:
    with op.batch_alter_table("sales_orders") as batch_op:
        batch_op.drop_constraint("ck_sales_orders_status", type_="check")
        batch_op.create_check_constraint("ck_sales_orders_status", _NEW_STATUS_CHECK)


def downgrade() -> None:
    # Fail before SQLite starts rebuilding the table. There is no lossless
    # mapping from the extra preparation states to the earlier status set.
    if not op.get_context().as_sql:
        incompatible = op.get_bind().scalar(
            sa.text(f"SELECT count(*) FROM sales_orders WHERE NOT ({_OLD_STATUS_CHECK})")
        )
        if incompatible:
            raise RuntimeError(
                f"Cannot downgrade while {incompatible} orders use JIT preparation statuses"
            )
    with op.batch_alter_table("sales_orders") as batch_op:
        batch_op.drop_constraint("ck_sales_orders_status", type_="check")
        batch_op.create_check_constraint("ck_sales_orders_status", _OLD_STATUS_CHECK)
