"""Complete legacy ERP drafts with the listing workbench matrix fields."""

from collections.abc import Sequence

from alembic import op
import sqlalchemy as sa


revision: str = "20261230_0024"
down_revision: str | None = "20261230_0023"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    inspector = sa.inspect(op.get_bind())
    if "product_listing_drafts" not in inspector.get_table_names():
        return

    existing = {column["name"] for column in inspector.get_columns("product_listing_drafts")}
    additions = (
        ("platform", sa.String(length=32), "'aliexpress'"),
        ("store_name", sa.String(length=255), "''"),
        ("title", sa.String(length=512), "''"),
        ("category_path", sa.String(length=512), "''"),
        ("attributes_json", sa.JSON(), "'{}'"),
        ("variants_json", sa.JSON(), "'[]'"),
        ("images_json", sa.JSON(), "'[]'"),
        ("packaging_json", sa.JSON(), "'{}'"),
        ("logistics_json", sa.JSON(), "'{}'"),
        ("selling_points_json", sa.JSON(), "'[]'"),
        ("desktop_description", sa.Text(), "''"),
        ("mobile_description", sa.Text(), "''"),
        ("status", sa.String(length=16), "'DRAFT'"),
        ("platform_push_status", sa.String(length=32), "'not_connected'"),
        ("dianxiaomi_push_status", sa.String(length=32), "'not_connected'"),
        ("created_at", sa.DateTime(timezone=True), "CURRENT_TIMESTAMP"),
        ("updated_at", sa.DateTime(timezone=True), "CURRENT_TIMESTAMP"),
    )
    for name, column_type, default in additions:
        if name not in existing:
            op.add_column(
                "product_listing_drafts",
                sa.Column(name, column_type, server_default=sa.text(default), nullable=False),
            )

    if "product_id" in existing:
        with op.batch_alter_table("product_listing_drafts") as batch_op:
            batch_op.alter_column("product_id", existing_type=sa.Integer(), nullable=True)

    index_names = {
        index["name"] for index in sa.inspect(op.get_bind()).get_indexes("product_listing_drafts")
    }
    if "ix_listing_drafts_updated_at" not in index_names:
        op.create_index(
            "ix_listing_drafts_updated_at", "product_listing_drafts", ["updated_at"]
        )
    if "ix_listing_drafts_platform_status" not in index_names:
        op.create_index(
            "ix_listing_drafts_platform_status",
            "product_listing_drafts",
            ["platform", "status"],
        )


def downgrade() -> None:
    # Keep all matrix data when reverting this compatibility migration. The
    # prior database shape differs between installations of the legacy ERP.
    pass
