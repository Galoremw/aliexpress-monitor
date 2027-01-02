"""Mark newly automatic browser store rounds without reclassifying legacy runs."""

from collections.abc import Sequence

from alembic import op
import sqlalchemy as sa


revision: str = "20261214_0023"
down_revision: str | None = "20261106_0022"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "browser_collection_runs",
        sa.Column(
            "automatic_store_dispatch",
            sa.Boolean(),
            nullable=False,
            server_default=sa.text("false"),
        ),
    )


def downgrade() -> None:
    op.drop_column("browser_collection_runs", "automatic_store_dispatch")
