"""Add persistent warehouse stock remarks for the inventory workbench."""

from collections.abc import Sequence

from alembic import op
import sqlalchemy as sa


revision: str = "20261230_0026"
down_revision: str | None = "20261230_0025"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column("inventory_stocks", sa.Column("remarks", sa.Text(), nullable=True))


def downgrade() -> None:
    op.drop_column("inventory_stocks", "remarks")
