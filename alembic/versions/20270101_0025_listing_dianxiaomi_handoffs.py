"""Queue idempotent listing-draft handoffs for Dianxiaomi."""

from collections.abc import Sequence

from alembic import op
import sqlalchemy as sa


revision: str = "20270101_0025"
down_revision: str | None = "20261231_0029"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "listing_dianxiaomi_handoffs",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("draft_id", sa.Integer(), nullable=False),
        sa.Column("target", sa.String(length=32), server_default="collection_box", nullable=False),
        sa.Column("idempotency_key", sa.String(length=64), nullable=False),
        sa.Column("payload_json", sa.JSON(), nullable=False),
        sa.Column("status", sa.String(length=32), server_default="PENDING", nullable=False),
        sa.Column("worker_id", sa.String(length=128), nullable=True),
        sa.Column("external_id", sa.String(length=128), nullable=True),
        sa.Column("error_message", sa.Text(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("claimed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("lease_expires_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("completed_at", sa.DateTime(timezone=True), nullable=True),
        sa.CheckConstraint(
            "target IN ('collection_box', 'pending_draft')",
            name="ck_listing_dianxiaomi_handoffs_target",
        ),
        sa.CheckConstraint(
            "status IN ('PENDING', 'CLAIMED', 'SUCCEEDED', 'FAILED', 'CANCELED')",
            name="ck_listing_dianxiaomi_handoffs_status",
        ),
        sa.ForeignKeyConstraint(
            ["draft_id"], ["product_listing_drafts.id"], ondelete="CASCADE"
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint(
            "idempotency_key", name="uq_listing_dianxiaomi_handoffs_idempotency"
        ),
    )
    op.create_index(
        "ix_listing_dianxiaomi_handoffs_status_created",
        "listing_dianxiaomi_handoffs",
        ["status", "created_at"],
    )
    op.create_index(
        "ix_listing_dianxiaomi_handoffs_draft_created",
        "listing_dianxiaomi_handoffs",
        ["draft_id", "created_at"],
    )


def downgrade() -> None:
    op.drop_index(
        "ix_listing_dianxiaomi_handoffs_draft_created",
        table_name="listing_dianxiaomi_handoffs",
    )
    op.drop_index(
        "ix_listing_dianxiaomi_handoffs_status_created",
        table_name="listing_dianxiaomi_handoffs",
    )
    op.drop_table("listing_dianxiaomi_handoffs")
