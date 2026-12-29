"""Add the AliExpress managed online listings board."""

from collections.abc import Sequence

from alembic import op
import sqlalchemy as sa


revision: str = "20261230_0025"
down_revision: str | None = "20261230_0024"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "online_listings",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("product_id", sa.String(length=64), nullable=False),
        sa.Column("store_name", sa.String(length=128), nullable=False),
        sa.Column("title", sa.String(length=512), nullable=False),
        sa.Column("category_name", sa.String(length=128), nullable=True),
        sa.Column(
            "fulfillment_type",
            sa.String(length=32),
            server_default="国内履约",
            nullable=False,
        ),
        sa.Column(
            "status", sa.String(length=32), server_default="SELLING", nullable=False
        ),
        sa.Column("image_url", sa.String(length=1024), nullable=True),
        sa.Column("variants_json", sa.JSON(), nullable=False),
        sa.Column("notes", sa.Text(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.CheckConstraint(
            "status IN ('SELLING', 'DELISTED', 'PENDING', 'AUDITING', 'REJECTED')",
            name="ck_online_listings_status",
        ),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_online_listings_product_id", "online_listings", ["product_id"])
    op.create_index("ix_online_listings_store_name", "online_listings", ["store_name"])
    op.create_index("ix_online_listings_status", "online_listings", ["status"])


def downgrade() -> None:
    op.drop_index("ix_online_listings_status", table_name="online_listings")
    op.drop_index("ix_online_listings_store_name", table_name="online_listings")
    op.drop_index("ix_online_listings_product_id", table_name="online_listings")
    op.drop_table("online_listings")
