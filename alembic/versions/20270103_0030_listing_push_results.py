"""Persist save-only listing push outcomes after the ERP listing migrations."""

from collections.abc import Sequence

from alembic import op
import sqlalchemy as sa


revision: str = "20270103_0030"
down_revision: str | None = "20270102_0026"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "product_listing_drafts",
        sa.Column("platform_push_result_json", sa.JSON(), nullable=False, server_default="{}"),
    )
    op.add_column(
        "product_listing_drafts",
        sa.Column("dianxiaomi_push_result_json", sa.JSON(), nullable=False, server_default="{}"),
    )


def downgrade() -> None:
    op.drop_column("product_listing_drafts", "dianxiaomi_push_result_json")
    op.drop_column("product_listing_drafts", "platform_push_result_json")
