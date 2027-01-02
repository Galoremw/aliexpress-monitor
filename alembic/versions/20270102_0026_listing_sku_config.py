"""Persist per-draft SKU generation settings."""

from collections.abc import Sequence

from alembic import op
import sqlalchemy as sa


revision: str = "20270102_0026"
down_revision: str | None = "20270101_0025"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "product_listing_drafts",
        sa.Column("sku_config_json", sa.JSON(), nullable=False, server_default="{}"),
    )


def downgrade() -> None:
    op.drop_column("product_listing_drafts", "sku_config_json")
