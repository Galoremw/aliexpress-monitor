"""Add the self-hosted ERP warehouse and inventory foundation."""

from collections.abc import Sequence

from alembic import op
import sqlalchemy as sa


revision: str = "20261229_0023"
down_revision: str | None = "20261214_0023"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "warehouses",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("code", sa.String(length=32), nullable=False),
        sa.Column("name", sa.String(length=128), nullable=False),
        sa.Column("address", sa.Text(), nullable=True),
        sa.Column("owner_name", sa.String(length=128), nullable=True),
        sa.Column("is_default", sa.Boolean(), server_default=sa.false(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.current_timestamp(), nullable=False),
        sa.UniqueConstraint("code", name="uq_warehouses_code"),
    )
    op.create_table(
        "warehouse_locations",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("warehouse_id", sa.Integer(), nullable=False),
        sa.Column("zone_name", sa.String(length=128), nullable=False),
        sa.Column("shelf_code", sa.String(length=64), nullable=False),
        sa.ForeignKeyConstraint(["warehouse_id"], ["warehouses.id"], ondelete="CASCADE"),
        sa.UniqueConstraint(
            "warehouse_id", "zone_name", "shelf_code", name="uq_warehouse_location_shelf"
        ),
    )
    op.create_index(
        "ix_warehouse_locations_warehouse_zone",
        "warehouse_locations",
        ["warehouse_id", "zone_name"],
    )
    op.create_table(
        "commodity_products",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("sku", sa.String(length=128), nullable=False),
        sa.Column("name_zh", sa.String(length=255), nullable=False),
        sa.Column("name_en", sa.String(length=255), nullable=True),
        sa.Column("product_type", sa.String(length=16), server_default="SINGLE", nullable=False),
        sa.Column("cost_price", sa.Numeric(14, 4), server_default="0", nullable=False),
        sa.Column("length_mm", sa.Numeric(10, 2), nullable=True),
        sa.Column("width_mm", sa.Numeric(10, 2), nullable=True),
        sa.Column("height_mm", sa.Numeric(10, 2), nullable=True),
        sa.Column("net_weight_g", sa.Numeric(12, 3), nullable=True),
        sa.Column("filament_type", sa.String(length=128), nullable=True),
        sa.Column("sliced_weight_g", sa.Numeric(12, 3), nullable=True),
        sa.Column("print_duration_minutes", sa.Numeric(12, 2), nullable=True),
        sa.Column("carton_model", sa.String(length=128), nullable=True),
        sa.Column("suggested_shipping_weight_g", sa.Numeric(12, 3), nullable=True),
        sa.Column("nas_directory_unc", sa.String(length=2048), nullable=True),
        sa.Column("model_3mf_filename", sa.String(length=255), nullable=True),
        sa.Column("gallery_json", sa.JSON(), server_default=sa.text("'[]'"), nullable=False),
        sa.Column("source_channel", sa.String(length=64), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.current_timestamp(), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.current_timestamp(), nullable=False),
        sa.CheckConstraint(
            "product_type IN ('SINGLE', 'BUNDLE')", name="ck_commodity_products_type"
        ),
        sa.CheckConstraint("cost_price >= 0", name="ck_commodity_products_cost_nonnegative"),
        sa.CheckConstraint(
            "(length_mm IS NULL OR length_mm >= 0) AND "
            "(width_mm IS NULL OR width_mm >= 0) AND "
            "(height_mm IS NULL OR height_mm >= 0) AND "
            "(net_weight_g IS NULL OR net_weight_g >= 0) AND "
            "(sliced_weight_g IS NULL OR sliced_weight_g >= 0) AND "
            "(print_duration_minutes IS NULL OR print_duration_minutes >= 0) AND "
            "(suggested_shipping_weight_g IS NULL OR suggested_shipping_weight_g >= 0)",
            name="ck_commodity_products_spec_nonnegative",
        ),
        sa.UniqueConstraint("sku", name="uq_commodity_products_sku"),
    )
    op.create_index("ix_commodity_products_type", "commodity_products", ["product_type"])
    op.create_table(
        "inventory_stocks",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("warehouse_id", sa.Integer(), nullable=False),
        sa.Column("product_id", sa.Integer(), nullable=False),
        sa.Column("location_id", sa.Integer(), nullable=True),
        sa.Column("total_quantity", sa.Integer(), server_default="0", nullable=False),
        sa.Column("reserved_quantity", sa.Integer(), server_default="0", nullable=False),
        sa.Column("available_quantity", sa.Integer(), server_default="0", nullable=False),
        sa.Column("in_transit_quantity", sa.Integer(), server_default="0", nullable=False),
        sa.Column("safety_stock_min", sa.Integer(), server_default="0", nullable=False),
        sa.Column("safety_stock_max", sa.Integer(), nullable=True),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.current_timestamp(), nullable=False),
        sa.ForeignKeyConstraint(["warehouse_id"], ["warehouses.id"], ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["product_id"], ["commodity_products.id"], ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["location_id"], ["warehouse_locations.id"], ondelete="SET NULL"),
        sa.UniqueConstraint("warehouse_id", "product_id", name="uq_inventory_stock_warehouse_sku"),
        sa.CheckConstraint("total_quantity >= 0", name="ck_inventory_stock_total_nonnegative"),
        sa.CheckConstraint("reserved_quantity >= 0", name="ck_inventory_stock_reserved_nonnegative"),
        sa.CheckConstraint("available_quantity >= 0", name="ck_inventory_stock_available_nonnegative"),
        sa.CheckConstraint("in_transit_quantity >= 0", name="ck_inventory_stock_transit_nonnegative"),
        sa.CheckConstraint("safety_stock_min >= 0", name="ck_inventory_stock_safety_nonnegative"),
        sa.CheckConstraint("reserved_quantity <= total_quantity", name="ck_inventory_stock_reserved_lte_total"),
        sa.CheckConstraint(
            "available_quantity + reserved_quantity = total_quantity",
            name="ck_inventory_stock_available_balance",
        ),
        sa.CheckConstraint(
            "safety_stock_max IS NULL OR safety_stock_max >= safety_stock_min",
            name="ck_inventory_stock_safety_bounds",
        ),
    )
    op.create_index(
        "ix_inventory_stock_warehouse_available",
        "inventory_stocks",
        ["warehouse_id", "available_quantity"],
    )
    op.create_index("ix_inventory_stock_product", "inventory_stocks", ["product_id"])
    op.create_table(
        "inventory_transactions",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("product_id", sa.Integer(), nullable=False),
        sa.Column("warehouse_id", sa.Integer(), nullable=False),
        sa.Column("location_id", sa.Integer(), nullable=True),
        sa.Column("transaction_type", sa.String(length=24), nullable=False),
        sa.Column("quantity_change", sa.Integer(), nullable=False),
        sa.Column("quantity_before", sa.Integer(), nullable=False),
        sa.Column("quantity_after", sa.Integer(), nullable=False),
        sa.Column("unit_cost", sa.Numeric(14, 4), nullable=True),
        sa.Column("reference_no", sa.String(length=128), nullable=True),
        sa.Column("remarks", sa.Text(), nullable=True),
        sa.Column("operator_name", sa.String(length=128), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.current_timestamp(), nullable=False),
        sa.ForeignKeyConstraint(["product_id"], ["commodity_products.id"], ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["warehouse_id"], ["warehouses.id"], ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["location_id"], ["warehouse_locations.id"], ondelete="SET NULL"),
        sa.CheckConstraint(
            "transaction_type IN ('3D打印入库', '采购入库', '订单出库', '报损', '盘点调整')",
            name="ck_inventory_transaction_type",
        ),
        sa.CheckConstraint("quantity_change <> 0", name="ck_inventory_transaction_change_nonzero"),
        sa.CheckConstraint("quantity_before >= 0", name="ck_inventory_transaction_before_nonnegative"),
        sa.CheckConstraint("quantity_after >= 0", name="ck_inventory_transaction_after_nonnegative"),
        sa.CheckConstraint(
            "quantity_after = quantity_before + quantity_change",
            name="ck_inventory_transaction_quantity_balance",
        ),
    )
    op.create_index(
        "ix_inventory_transactions_product_created",
        "inventory_transactions",
        ["product_id", "created_at"],
    )
    op.create_index(
        "ix_inventory_transactions_warehouse_created",
        "inventory_transactions",
        ["warehouse_id", "created_at"],
    )
    op.create_index(
        "ix_inventory_transactions_reference", "inventory_transactions", ["reference_no"]
    )


def downgrade() -> None:
    op.drop_index("ix_inventory_transactions_reference", table_name="inventory_transactions")
    op.drop_index(
        "ix_inventory_transactions_warehouse_created", table_name="inventory_transactions"
    )
    op.drop_index("ix_inventory_transactions_product_created", table_name="inventory_transactions")
    op.drop_table("inventory_transactions")
    op.drop_index("ix_inventory_stock_product", table_name="inventory_stocks")
    op.drop_index("ix_inventory_stock_warehouse_available", table_name="inventory_stocks")
    op.drop_table("inventory_stocks")
    op.drop_index("ix_commodity_products_type", table_name="commodity_products")
    op.drop_table("commodity_products")
    op.drop_index("ix_warehouse_locations_warehouse_zone", table_name="warehouse_locations")
    op.drop_table("warehouse_locations")
    op.drop_table("warehouses")
