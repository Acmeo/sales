"""add shipping fields to orders

Revision ID: b3d8f5e1a9c4
Revises: a7c1e9d2f4b8
Create Date: 2026-05-18 14:30:00.000000+00:00

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "b3d8f5e1a9c4"
down_revision: str | Sequence[str] | None = "a7c1e9d2f4b8"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "orders",
        sa.Column("shipping_arranged_at", sa.DateTime(timezone=True), nullable=True),
    )
    op.add_column(
        "orders",
        sa.Column("shipping_tracking_number", sa.String(length=128), nullable=True),
    )


def downgrade() -> None:
    op.drop_column("orders", "shipping_tracking_number")
    op.drop_column("orders", "shipping_arranged_at")
