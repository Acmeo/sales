"""Outbox events for cross-totality communication.

The outbox table lives in the Sales database. Events are enqueued in the
same transaction that mutates Sales state, and dispatched asynchronously
by the outbox-relay process to Redis Streams for consumption by other
totalities (notifications, analytics).

The row id IS the event id that consumers see; they deduplicate by it.
"""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any
from uuid import UUID, uuid4

from sqlalchemy import JSON, Column, func
from sqlmodel import Field, Session, SQLModel, select


class OutboxStateError(Exception):
    """Raised when an outbox event is in the wrong state for a transition."""


class OutboxInvariantError(Exception):
    """Raised when an outbox event would be created with invalid data."""


class OutboxEvent(SQLModel, table=True):
    __tablename__ = "outbox_events"

    id: UUID = Field(default_factory=uuid4, primary_key=True)
    aggregate_type: str = Field(index=True, max_length=64)
    aggregate_id: str = Field(index=True, max_length=64)
    event_type: str = Field(max_length=128)
    payload: dict[str, Any] = Field(sa_column=Column(JSON, nullable=False))
    occurred_at: datetime = Field(index=True)
    published_at: datetime | None = Field(default=None, index=True)
    dispatch_attempts: int = Field(default=0)
    last_error: str | None = Field(default=None)

    def __init__(
        self,
        *,
        aggregate_type: str,
        aggregate_id: str,
        event_type: str,
        payload: dict[str, Any],
        occurred_at: datetime | None = None,
        **kwargs: Any,
    ) -> None:
        if not aggregate_type:
            raise OutboxInvariantError("aggregate_type must not be empty")
        if not aggregate_id:
            raise OutboxInvariantError("aggregate_id must not be empty")
        if not event_type:
            raise OutboxInvariantError("event_type must not be empty")
        if not isinstance(payload, dict):
            raise OutboxInvariantError("payload must be a dict")

        if occurred_at is None:
            occurred_at = datetime.now(UTC)
        elif occurred_at.tzinfo is None:
            raise OutboxInvariantError("occurred_at must be timezone-aware")

        super().__init__(
            aggregate_type=aggregate_type,
            aggregate_id=aggregate_id,
            event_type=event_type,
            payload=payload,
            occurred_at=occurred_at,
            **kwargs,
        )

    def mark_published(self) -> None:
        if self.published_at is not None:
            raise OutboxStateError(f"event {self.id} already published at {self.published_at}")
        self.published_at = datetime.now(UTC)
        self.last_error = None

    def record_failure(self, error: str) -> None:
        if self.published_at is not None:
            raise OutboxStateError(f"event {self.id} already published; cannot record failure")
        if not error:
            raise OutboxInvariantError("error message must not be empty")
        self.dispatch_attempts += 1
        self.last_error = error


def enqueue_event(
    session: Session,
    *,
    aggregate_type: str,
    aggregate_id: str,
    event_type: str,
    payload: dict[str, Any],
) -> OutboxEvent:
    """Add a new outbox event to the session. Caller commits."""
    event = OutboxEvent(
        aggregate_type=aggregate_type,
        aggregate_id=aggregate_id,
        event_type=event_type,
        payload=payload,
    )
    session.add(event)
    session.flush()
    return event


def load_unpublished_events(session: Session, limit: int = 100) -> list[OutboxEvent]:
    """Return unpublished events ordered by occurred_at, then id (stable tiebreak)."""
    stmt = (
        select(OutboxEvent)
        .where(OutboxEvent.published_at.is_(None))  # type: ignore[union-attr]
        .order_by(OutboxEvent.occurred_at, OutboxEvent.id)  # type: ignore[arg-type]
        .limit(limit)
    )
    return list(session.exec(stmt))


def count_unpublished_events(session: Session) -> int:
    stmt = (
        select(func.count()).select_from(OutboxEvent).where(OutboxEvent.published_at.is_(None))  # type: ignore[union-attr]
    )
    return int(session.exec(stmt).one())
