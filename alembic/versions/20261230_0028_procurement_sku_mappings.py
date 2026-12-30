"""Add AliExpress to 1688 procurement mappings and manual order audit fields."""

from collections.abc import Sequence

from alembic import op
import sqlalchemy as sa


revision: str = "20261230_0028"
down_revision: str | None = "20261230_0027"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "procurement_sku_mappings",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("product_id", sa.Integer(), nullable=False),
        sa.Column("store_name", sa.String(length=255), nullable=False),
        sa.Column("listing_product_id", sa.String(length=128), server_default="", nullable=False),
        sa.Column("platform_sku", sa.String(length=128), nullable=False),
        sa.Column("variant_key", sa.String(length=255), server_default="", nullable=False),
        sa.Column("source_offer_id", sa.String(length=128), nullable=True),
        sa.Column("source_offer_url", sa.String(length=2048), nullable=False),
        sa.Column("source_item_title", sa.String(length=512), server_default="", nullable=False),
        sa.Column("spec_values", sa.JSON(), nullable=False),
        sa.Column("unit_price", sa.Numeric(10, 4), nullable=False),
        sa.Column("currency", sa.String(length=8), server_default="CNY", nullable=False),
        sa.Column("moq", sa.Integer(), server_default="1", nullable=False),
        sa.Column("supplier_name", sa.String(length=255), nullable=False),
        sa.Column("wangwang", sa.String(length=128), nullable=True),
        sa.Column("notes", sa.Text(), nullable=True),
        sa.Column("is_active", sa.Boolean(), server_default=sa.true(), nullable=False),
        sa.Column("is_default", sa.Boolean(), server_default=sa.false(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.CheckConstraint("unit_price >= 0", name="ck_procurement_mapping_price_nonnegative"),
        sa.CheckConstraint("moq > 0", name="ck_procurement_mapping_moq_positive"),
        sa.CheckConstraint(
            "is_default = false OR is_active = true",
            name="ck_procurement_mapping_default_active",
        ),
        sa.CheckConstraint(
            "length(trim(store_name)) > 0 AND length(trim(platform_sku)) > 0",
            name="ck_procurement_mapping_identity_nonempty",
        ),
        sa.CheckConstraint(
            "length(trim(source_offer_url)) > 0",
            name="ck_procurement_mapping_offer_url_nonempty",
        ),
        sa.ForeignKeyConstraint(
            ["product_id"], ["commodity_products.id"], ondelete="RESTRICT"
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint(
            "store_name",
            "listing_product_id",
            "platform_sku",
            "variant_key",
            "source_offer_url",
            name="uq_procurement_mapping_source_offer",
        ),
    )
    op.create_index(
        "uq_procurement_mapping_default_sku_store",
        "procurement_sku_mappings",
        ["store_name", "platform_sku"],
        unique=True,
        sqlite_where=sa.text("is_default = 1"),
        postgresql_where=sa.text("is_default = true"),
    )
    op.create_index(
        "ix_procurement_mapping_product", "procurement_sku_mappings", ["product_id"]
    )
    op.create_index(
        "ix_procurement_mapping_active_default",
        "procurement_sku_mappings",
        ["is_active", "is_default"],
    )

    op.add_column(
        "purchasing_orders", sa.Column("ordered_at", sa.DateTime(timezone=True))
    )
    op.add_column(
        "purchasing_orders", sa.Column("reconciled_at", sa.DateTime(timezone=True))
    )
    with op.batch_alter_table("purchasing_orders") as batch_op:
        batch_op.drop_constraint("ck_purchasing_orders_status", type_="check")
        batch_op.create_check_constraint(
            "ck_purchasing_orders_status",
            "status IN ('draft', 'ordered_unpaid', 'pending_arrival', "
            "'partially_received', 'completed', 'reconciled', 'cancelled')",
        )

    with op.batch_alter_table("purchasing_order_items") as batch_op:
        batch_op.alter_column(
            "supplier_product_url",
            existing_type=sa.String(length=512),
            type_=sa.String(length=2048),
            existing_nullable=True,
        )
        batch_op.add_column(sa.Column("procurement_mapping_id", sa.Integer(), nullable=True))
        batch_op.add_column(sa.Column("source_store_name", sa.String(length=255)))
        batch_op.add_column(sa.Column("source_listing_product_id", sa.String(length=128)))
        batch_op.add_column(sa.Column("source_platform_sku", sa.String(length=128)))
        batch_op.add_column(sa.Column("source_variant_key", sa.String(length=255)))
        batch_op.create_foreign_key(
            "fk_purchasing_order_items_procurement_mapping",
            "procurement_sku_mappings",
            ["procurement_mapping_id"],
            ["id"],
            ondelete="SET NULL",
        )

    op.create_table(
        "procurement_order_audits",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("po_id", sa.Integer(), nullable=False),
        sa.Column("event_key", sa.String(length=160), nullable=False),
        sa.Column("event_type", sa.String(length=32), nullable=False),
        sa.Column("from_status", sa.String(length=32), nullable=True),
        sa.Column("to_status", sa.String(length=32), nullable=False),
        sa.Column("payload_json", sa.JSON(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.ForeignKeyConstraint(["po_id"], ["purchasing_orders.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("po_id", "event_key", name="uq_procurement_order_audit_event"),
    )
    op.create_index(
        "ix_procurement_order_audits_po_created",
        "procurement_order_audits",
        ["po_id", "created_at"],
    )


def downgrade() -> None:
    op.drop_index("ix_procurement_order_audits_po_created", table_name="procurement_order_audits")
    op.drop_table("procurement_order_audits")
    with op.batch_alter_table("purchasing_order_items") as batch_op:
        batch_op.drop_constraint(
            "fk_purchasing_order_items_procurement_mapping", type_="foreignkey"
        )
        batch_op.drop_column("source_variant_key")
        batch_op.drop_column("source_platform_sku")
        batch_op.drop_column("source_listing_product_id")
        batch_op.drop_column("source_store_name")
        batch_op.drop_column("procurement_mapping_id")
        batch_op.alter_column(
            "supplier_product_url",
            existing_type=sa.String(length=2048),
            type_=sa.String(length=512),
            existing_nullable=True,
        )
    with op.batch_alter_table("purchasing_orders") as batch_op:
        batch_op.drop_constraint("ck_purchasing_orders_status", type_="check")
        batch_op.create_check_constraint(
            "ck_purchasing_orders_status",
            "status IN ('draft', 'ordered_unpaid', 'pending_arrival', "
            "'partially_received', 'completed', 'cancelled')",
        )
    op.drop_column("purchasing_orders", "reconciled_at")
    op.drop_column("purchasing_orders", "ordered_at")
    op.drop_index("ix_procurement_mapping_active_default", table_name="procurement_sku_mappings")
    op.drop_index("ix_procurement_mapping_product", table_name="procurement_sku_mappings")
    op.drop_index("uq_procurement_mapping_default_sku_store", table_name="procurement_sku_mappings")
    op.drop_table("procurement_sku_mappings")
