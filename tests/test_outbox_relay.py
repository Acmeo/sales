from __future__ import annotations

import json
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from typing import Any
from unittest.mock import patch

import fakeredis
import pytest
import redis
from sqlmodel import Session, select

from sales.outbox import OutboxEvent, enqueue_event
from sales.outbox_relay import RelayResult, publish_pending_events
from sales.place_order import OrderRequestItem, place_order


@pytest.fixture
def enqueue(
    session: Session,
) -> Callable[..., OutboxEvent]:
    def _enqueue(
        *,
        aggregate_type: str = "Order",
        aggregate_id: str = "agg-1",
        event_type: str = "OrderConfirmed",
        payload: dict[str, Any] | None = None,
        occurred_at: datetime | None = None,
    ) -> OutboxEvent:
        event = enqueue_event(
            session,
            aggregate_type=aggregate_type,
            aggregate_id=aggregate_id,
            event_type=event_type,
            payload=payload if payload is not None else {"k": "v"},
        )
        if occurred_at is not None:
            event.occurred_at = occurred_at
            session.flush()
        return event

    return _enqueue


@pytest.fixture
def xrange_all() -> Callable[[fakeredis.FakeRedis, str], list[tuple[bytes, dict[bytes, bytes]]]]:
    def _xrange(client: fakeredis.FakeRedis, stream: str) -> list[tuple[bytes, dict[bytes, bytes]]]:
        return list(client.xrange(stream, min="-", max="+"))  # type: ignore[arg-type]

    return _xrange


def test_publish_pending_events_processes_all_pending(
    http_client_settings: None,
    session: Session,
    redis_client: fakeredis.FakeRedis,
    enqueue: Callable[..., OutboxEvent],
) -> None:
    enqueue(aggregate_id="agg-1")
    enqueue(aggregate_id="agg-2")
    enqueue(aggregate_id="agg-3")
    session.commit()

    results = publish_pending_events(session, redis_client)

    assert results == [RelayResult.PUBLISHED, RelayResult.PUBLISHED, RelayResult.PUBLISHED]

    session.expire_all()
    events = list(session.exec(select(OutboxEvent)))
    assert all(e.published_at is not None for e in events)

    assert redis_client.xlen("sales-test.order") == 3


def test_publish_pending_events_uses_per_aggregate_type_stream(
    http_client_settings: None,
    session: Session,
    redis_client: fakeredis.FakeRedis,
    enqueue: Callable[..., OutboxEvent],
) -> None:
    enqueue(aggregate_type="Order", aggregate_id="o-1")
    enqueue(aggregate_type="Order", aggregate_id="o-2")
    enqueue(aggregate_type="Refund", aggregate_id="r-1")
    session.commit()

    publish_pending_events(session, redis_client)

    assert redis_client.xlen("sales-test.order") == 2
    assert redis_client.xlen("sales-test.refund") == 1


def test_published_event_entry_has_expected_fields(
    http_client_settings: None,
    session: Session,
    redis_client: fakeredis.FakeRedis,
    enqueue: Callable[..., OutboxEvent],
    xrange_all: Callable[[fakeredis.FakeRedis, str], list[tuple[bytes, dict[bytes, bytes]]]],
) -> None:
    payload = {"order_id": "abc", "total": "121.00"}
    event = enqueue(payload=payload, event_type="OrderConfirmed", aggregate_id="agg-x")
    session.commit()

    publish_pending_events(session, redis_client)

    entries = xrange_all(redis_client, "sales-test.order")
    assert len(entries) == 1
    _, fields = entries[0]
    decoded = {k.decode(): v.decode() for k, v in fields.items()}
    assert decoded["event_id"] == str(event.id)
    assert decoded["event_type"] == "OrderConfirmed"
    assert decoded["aggregate_id"] == "agg-x"
    assert json.loads(decoded["payload"]) == payload
    # occurred_at must round-trip through ISO 8601. Tz preservation depends
    # on the storage column; SQLite strips tz on read, Postgres preserves it.
    parsed = datetime.fromisoformat(decoded["occurred_at"])
    assert isinstance(parsed, datetime)


def test_published_event_id_matches_outbox_row_id(
    http_client_settings: None,
    session: Session,
    redis_client: fakeredis.FakeRedis,
    enqueue: Callable[..., OutboxEvent],
    xrange_all: Callable[[fakeredis.FakeRedis, str], list[tuple[bytes, dict[bytes, bytes]]]],
) -> None:
    event = enqueue()
    session.commit()
    row_id = str(event.id)

    publish_pending_events(session, redis_client)

    entries = xrange_all(redis_client, "sales-test.order")
    assert len(entries) == 1
    _, fields = entries[0]
    assert fields[b"event_id"].decode() == row_id


def test_publish_pending_events_respects_batch_size(
    http_client_settings: None,
    session: Session,
    redis_client: fakeredis.FakeRedis,
    enqueue: Callable[..., OutboxEvent],
) -> None:
    for i in range(5):
        enqueue(aggregate_id=f"agg-{i}")
    session.commit()

    results = publish_pending_events(session, redis_client, batch_size=2)

    assert len(results) == 2
    assert all(r == RelayResult.PUBLISHED for r in results)
    assert redis_client.xlen("sales-test.order") == 2

    session.expire_all()
    pending = list(
        session.exec(select(OutboxEvent).where(OutboxEvent.published_at.is_(None)))  # type: ignore[union-attr]
    )
    assert len(pending) == 3


def test_publish_pending_events_returns_empty_when_no_pending(
    http_client_settings: None,
    session: Session,
    redis_client: fakeredis.FakeRedis,
) -> None:
    results = publish_pending_events(session, redis_client)
    assert results == []
    assert redis_client.xlen("sales-test.order") == 0


def test_publish_pending_events_ignores_already_published(
    http_client_settings: None,
    session: Session,
    redis_client: fakeredis.FakeRedis,
    enqueue: Callable[..., OutboxEvent],
) -> None:
    e1 = enqueue(aggregate_id="a")
    e2 = enqueue(aggregate_id="b")
    enqueue(aggregate_id="c")
    e1.mark_published()
    e2.mark_published()
    session.commit()

    results = publish_pending_events(session, redis_client)

    assert results == [RelayResult.PUBLISHED]
    assert redis_client.xlen("sales-test.order") == 1


def test_publish_pending_events_processes_in_occurred_at_order(
    http_client_settings: None,
    session: Session,
    redis_client: fakeredis.FakeRedis,
    enqueue: Callable[..., OutboxEvent],
    xrange_all: Callable[[fakeredis.FakeRedis, str], list[tuple[bytes, dict[bytes, bytes]]]],
) -> None:
    base = datetime.now(UTC)
    enqueue(aggregate_id="middle", occurred_at=base + timedelta(seconds=10))
    enqueue(aggregate_id="oldest", occurred_at=base)
    enqueue(aggregate_id="newest", occurred_at=base + timedelta(seconds=20))
    session.commit()

    publish_pending_events(session, redis_client)

    entries = xrange_all(redis_client, "sales-test.order")
    aggregate_ids = [f[b"aggregate_id"].decode() for _, f in entries]
    assert aggregate_ids == ["oldest", "middle", "newest"]


def test_publish_event_redis_failure_records_failure_and_keeps_unpublished(
    http_client_settings: None,
    session: Session,
    redis_client: fakeredis.FakeRedis,
    enqueue: Callable[..., OutboxEvent],
) -> None:
    event = enqueue()
    session.commit()

    with patch.object(redis_client, "xadd", side_effect=redis.ConnectionError("simulated outage")):
        results = publish_pending_events(session, redis_client)

    assert results == [RelayResult.FAILED]

    session.expire_all()
    db_event = session.exec(select(OutboxEvent).where(OutboxEvent.id == event.id)).one()
    assert db_event.published_at is None
    assert db_event.dispatch_attempts == 1
    assert db_event.last_error is not None
    assert "simulated outage" in db_event.last_error


def test_publish_event_redis_failure_increments_attempts_on_subsequent_passes(
    http_client_settings: None,
    session: Session,
    redis_client: fakeredis.FakeRedis,
    enqueue: Callable[..., OutboxEvent],
) -> None:
    event = enqueue()
    session.commit()

    with patch.object(redis_client, "xadd", side_effect=redis.ConnectionError("first fail")):
        publish_pending_events(session, redis_client)
    with patch.object(redis_client, "xadd", side_effect=redis.ConnectionError("second fail")):
        publish_pending_events(session, redis_client)

    session.expire_all()
    db_event = session.exec(select(OutboxEvent).where(OutboxEvent.id == event.id)).one()
    assert db_event.published_at is None
    assert db_event.dispatch_attempts == 2
    assert "second fail" in (db_event.last_error or "")


def test_publish_event_after_failure_eventually_succeeds(
    http_client_settings: None,
    session: Session,
    redis_client: fakeredis.FakeRedis,
    enqueue: Callable[..., OutboxEvent],
) -> None:
    event = enqueue()
    session.commit()

    with patch.object(redis_client, "xadd", side_effect=redis.ConnectionError("transient")):
        publish_pending_events(session, redis_client)

    results = publish_pending_events(session, redis_client)
    assert results == [RelayResult.PUBLISHED]

    session.expire_all()
    db_event = session.exec(select(OutboxEvent).where(OutboxEvent.id == event.id)).one()
    assert db_event.published_at is not None
    assert db_event.dispatch_attempts == 1  # not reset by successful publish
    assert redis_client.xlen("sales-test.order") == 1


def test_place_order_event_reaches_redis_via_relay(
    http_client_settings: None,
    session: Session,
    redis_client: fakeredis.FakeRedis,
    mount_identity_success: Callable[..., None],
    mount_catalog_prices_success: Callable[..., None],
    mount_catalog_availability_success: Callable[..., None],
    mount_payment_success: Callable[..., None],
    xrange_all: Callable[[fakeredis.FakeRedis, str], list[tuple[bytes, dict[bytes, bytes]]]],
) -> None:
    """End-to-end: place_order enqueues OrderConfirmed, relay drains to Redis."""
    from uuid import uuid4

    customer_id = str(uuid4())
    product_id = str(uuid4())
    mount_identity_success(customer_id=customer_id)
    mount_catalog_prices_success(items=[(product_id, "Widget", "50.00", "EUR")])
    mount_catalog_availability_success(items=[(product_id, 10)])
    mount_payment_success(reference="ref-relay-e2e")

    order = place_order(
        session=session,
        session_token="tok",
        items=[OrderRequestItem(product_id=product_id, quantity=2)],
        payment_method_token="pm-tok",
    )

    pending = list(
        session.exec(select(OutboxEvent).where(OutboxEvent.published_at.is_(None)))  # type: ignore[union-attr]
    )
    assert len(pending) == 1
    assert pending[0].event_type == "OrderConfirmed"

    results = publish_pending_events(session, redis_client)
    assert results == [RelayResult.PUBLISHED]

    entries = xrange_all(redis_client, "sales-test.order")
    assert len(entries) == 1
    _, fields = entries[0]
    payload = json.loads(fields[b"payload"].decode())
    assert payload["order_id"] == str(order.id)
    assert payload["customer_id"] == customer_id
    assert payload["total"] == "121.00"
    assert payload["currency"] == "EUR"
