"""Outbox relay for Sales.

The outbox relay drains outbox_events to Redis Streams. For each
unpublished event (published_at IS NULL):

  1. XADD to "<prefix>.<aggregate_type_lowercase>"
  2. mark_published() on the event
  3. commit

If XADD fails, record_failure(error) is called; the event stays
unpublished and the next pass retries. If the process crashes between
XADD and commit, the event is published in Redis but unpublished in
DB; the next pass re-publishes. This is at-least-once delivery and
consumers must deduplicate by event_id.

The loop and signal-handling entry point live elsewhere; this module
exposes pure orchestration functions for testability.
"""

from __future__ import annotations

import json
from enum import StrEnum

import redis
from sqlmodel import Session, select

from sales.config import get_settings
from sales.outbox import OutboxEvent


class RelayResult(StrEnum):
    PUBLISHED = "published"
    FAILED = "failed"


def publish_pending_events(
    session: Session,
    redis_client: redis.Redis,
    batch_size: int = 100,
) -> list[RelayResult]:
    """Publish unpublished outbox events to Redis Streams.

    Uses SELECT FOR UPDATE SKIP LOCKED so multiple replicas can run
    concurrently against Postgres without conflict. SQLite ignores the
    clause; unit tests assume a single relay.
    """
    stmt = (
        select(OutboxEvent)
        .where(OutboxEvent.published_at.is_(None))  # type: ignore[union-attr]
        .order_by(OutboxEvent.occurred_at, OutboxEvent.id)  # type: ignore[arg-type]
        .limit(batch_size)
        .with_for_update(skip_locked=True)
    )
    pending = list(session.exec(stmt))

    results: list[RelayResult] = []
    for event in pending:
        result = _publish_event(session, redis_client, event)
        results.append(result)
    return results


def _publish_event(
    session: Session,
    redis_client: redis.Redis,
    event: OutboxEvent,
) -> RelayResult:
    settings = get_settings()
    stream_name = f"{settings.outbox_stream_prefix}.{event.aggregate_type.lower()}"
    entry = {
        "event_id": str(event.id),
        "event_type": event.event_type,
        "aggregate_id": event.aggregate_id,
        "occurred_at": event.occurred_at.isoformat(),
        "payload": json.dumps(event.payload),
    }
    try:
        redis_client.xadd(stream_name, entry)  # type: ignore[arg-type]
    except redis.RedisError as exc:
        event.record_failure(str(exc))
        session.commit()
        return RelayResult.FAILED

    event.mark_published()
    session.commit()
    return RelayResult.PUBLISHED
