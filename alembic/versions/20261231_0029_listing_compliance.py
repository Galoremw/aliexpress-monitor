"""Add listing compliance templates and draft customs data."""

from collections.abc import Sequence

from alembic import op
import sqlalchemy as sa


revision: str = "20261231_0029"
down_revision: str | None = "20261230_0028"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "listing_compliance_templates",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("name", sa.String(length=128), server_default="", nullable=False),
        sa.Column("store_name", sa.String(length=255), server_default="", nullable=False),
        sa.Column("category_path", sa.String(length=512), server_default="", nullable=False),
        sa.Column("defaults_json", sa.JSON(), server_default=sa.text("'{}'"), nullable=False),
        sa.Column(
            "responsible_person_options_json",
            sa.JSON(),
            server_default=sa.text("'[]'"),
            nullable=False,
        ),
        sa.Column("is_active", sa.Boolean(), server_default=sa.true(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint(
            "length(trim(store_name)) > 0 OR length(trim(category_path)) > 0",
            name="ck_listing_compliance_template_scope_nonempty",
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint(
            "store_name", "category_path", name="uq_listing_compliance_template_scope"
        ),
    )
    op.create_index(
        "ix_listing_compliance_template_scope_active",
        "listing_compliance_templates",
        ["store_name", "category_path", "is_active"],
    )
    with op.batch_alter_table("product_listing_drafts") as batch_op:
        batch_op.add_column(sa.Column("compliance_template_id", sa.Integer(), nullable=True))
        batch_op.add_column(
            sa.Column(
                "compliance_json",
                sa.JSON(),
                server_default=sa.text("'{}'"),
                nullable=False,
            )
        )
        batch_op.create_foreign_key(
            "fk_listing_drafts_compliance_template",
            "listing_compliance_templates",
            ["compliance_template_id"],
            ["id"],
            ondelete="SET NULL",
        )


def downgrade() -> None:
    with op.batch_alter_table("product_listing_drafts") as batch_op:
        batch_op.drop_column("compliance_json")
        batch_op.drop_constraint("fk_listing_drafts_compliance_template", type_="foreignkey")
        batch_op.drop_column("compliance_template_id")
    op.drop_index(
        "ix_listing_compliance_template_scope_active", table_name="listing_compliance_templates"
    )
    op.drop_table("listing_compliance_templates")
