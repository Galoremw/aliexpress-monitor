"""Add product listing drafts for the ERP workbench."""

from collections.abc import Sequence

from alembic import op
import sqlalchemy as sa


revision: str = "20261230_0023"
down_revision: str | None = "20261106_0022"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "product_listing_drafts",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("platform", sa.String(length=32), server_default="aliexpress", nullable=False),
        sa.Column("store_name", sa.String(length=255), server_default="", nullable=False),
        sa.Column("title", sa.String(length=512), server_default="", nullable=False),
        sa.Column("category_path", sa.String(length=512), server_default="", nullable=False),
        sa.Column("attributes_json", sa.JSON(), nullable=False),
        sa.Column("variants_json", sa.JSON(), nullable=False),
        sa.Column("images_json", sa.JSON(), nullable=False),
        sa.Column("packaging_json", sa.JSON(), nullable=False),
        sa.Column("logistics_json", sa.JSON(), nullable=False),
        sa.Column("selling_points_json", sa.JSON(), nullable=False),
        sa.Column("desktop_description", sa.Text(), server_default="", nullable=False),
        sa.Column("mobile_description", sa.Text(), server_default="", nullable=False),
        sa.Column("status", sa.String(length=16), server_default="DRAFT", nullable=False),
        sa.Column("platform_push_status", sa.String(length=32), server_default="not_connected", nullable=False),
        sa.Column("dianxiaomi_push_status", sa.String(length=32), server_default="not_connected", nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint(
            "platform IN ('aliexpress', 'managed')", name="ck_listing_drafts_platform"
        ),
        sa.CheckConstraint("status IN ('DRAFT', 'READY')", name="ck_listing_drafts_status"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_listing_drafts_updated_at", "product_listing_drafts", ["updated_at"])
    op.create_index(
        "ix_listing_drafts_platform_status",
        "product_listing_drafts",
        ["platform", "status"],
    )


def downgrade() -> None:
    op.drop_index("ix_listing_drafts_platform_status", table_name="product_listing_drafts")
    op.drop_index("ix_listing_drafts_updated_at", table_name="product_listing_drafts")
    op.drop_table("product_listing_drafts")
