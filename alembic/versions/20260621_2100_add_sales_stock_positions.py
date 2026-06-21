"""add sales_stock_positions table with seed for prod-001

Revision ID: d7f9a2c4e8b3
Revises: c5e2a9d8b6f1
Create Date: 2026-06-21 21:00:00.000000+00:00

Adds the Sales-internal stock counter so place_order can transactionally
reserve stock with no oversell window. Catalog remains the master of
physical inventory; this table holds the consume-side counter that Sales
itself decrements under transaction. Seeded with prod-001=100 to match
the catalog seed used by the integration suite.
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "d7f9a2c4e8b3"
down_revision: str | Sequence[str] | None = "c5e2a9d8b6f1"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "sales_stock_positions",
        sa.Column("product_id", sa.String(), nullable=False),
        sa.Column("available", sa.Integer(), nullable=False, server_default="0"),
        sa.PrimaryKeyConstraint("product_id"),
    )
    # Seed the integration fixture. In a real deployment this row would
    # be populated by a sync job from catalog or by a stock-replenishment
    # event consumer; for the reference, a static seed matching catalog
    # is sufficient and keeps the demo self-contained.
    op.execute(
        "INSERT INTO sales_stock_positions (product_id, available) "
        "VALUES ('prod-001', 100)"
    )


def downgrade() -> None:
    op.drop_table("sales_stock_positions")
