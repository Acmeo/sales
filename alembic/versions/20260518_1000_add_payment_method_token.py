"""add payment_method_token to payment_records

Revision ID: a7c1e9d2f4b8
Revises: f1a4b8c2e7d3
Create Date: 2026-05-18 10:00:00.000000+00:00

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "a7c1e9d2f4b8"
down_revision: str | Sequence[str] | None = "f1a4b8c2e7d3"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "payment_records",
        sa.Column("payment_method_token", sa.String(length=128), nullable=False),
    )


def downgrade() -> None:
    op.drop_column("payment_records", "payment_method_token")
