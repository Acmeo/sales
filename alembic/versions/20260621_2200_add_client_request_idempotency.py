"""add client_request_idempotency table

Revision ID: e3b1f7d9c5a2
Revises: d7f9a2c4e8b3
Create Date: 2026-06-21 22:00:00.000000+00:00

Stores terminal HTTP responses keyed by the client-supplied
Idempotency-Key, so a retried POST that already created an Order
replays the original response instead of creating a second Order.
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "e3b1f7d9c5a2"
down_revision: str | Sequence[str] | None = "d7f9a2c4e8b3"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "client_request_idempotency",
        sa.Column("key", sa.String(length=255), nullable=False),
        sa.Column("response_status", sa.Integer(), nullable=False),
        sa.Column("response_body", sa.JSON(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint("key"),
    )


def downgrade() -> None:
    op.drop_table("client_request_idempotency")
