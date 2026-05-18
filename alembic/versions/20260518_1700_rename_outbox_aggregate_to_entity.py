"""rename outbox_events aggregate_* columns to entity_*

Revision ID: c5e2a9d8b6f1
Revises: b3d8f5e1a9c4
Create Date: 2026-05-18 17:00:00.000000+00:00

"""

from collections.abc import Sequence

from alembic import op

revision: str = "c5e2a9d8b6f1"
down_revision: str | Sequence[str] | None = "b3d8f5e1a9c4"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.drop_index(op.f("ix_outbox_events_aggregate_type"), table_name="outbox_events")
    op.drop_index(op.f("ix_outbox_events_aggregate_id"), table_name="outbox_events")

    op.alter_column("outbox_events", "aggregate_type", new_column_name="entity_type")
    op.alter_column("outbox_events", "aggregate_id", new_column_name="entity_id")

    op.create_index(
        op.f("ix_outbox_events_entity_type"),
        "outbox_events",
        ["entity_type"],
        unique=False,
    )
    op.create_index(
        op.f("ix_outbox_events_entity_id"),
        "outbox_events",
        ["entity_id"],
        unique=False,
    )


def downgrade() -> None:
    op.drop_index(op.f("ix_outbox_events_entity_id"), table_name="outbox_events")
    op.drop_index(op.f("ix_outbox_events_entity_type"), table_name="outbox_events")

    op.alter_column("outbox_events", "entity_id", new_column_name="aggregate_id")
    op.alter_column("outbox_events", "entity_type", new_column_name="aggregate_type")

    op.create_index(
        op.f("ix_outbox_events_aggregate_id"),
        "outbox_events",
        ["aggregate_id"],
        unique=False,
    )
    op.create_index(
        op.f("ix_outbox_events_aggregate_type"),
        "outbox_events",
        ["aggregate_type"],
        unique=False,
    )
