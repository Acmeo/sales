from datetime import UTC, datetime, timedelta
from uuid import UUID

import pytest
from sqlmodel import Session

from sales.outbox import (
    OutboxEvent,
    OutboxInvariantError,
    OutboxStateError,
    count_unpublished_events,
    enqueue_event,
    load_unpublished_events,
)


def test_empty_aggregate_type_raises() -> None:
    with pytest.raises(OutboxInvariantError):
        OutboxEvent(
            aggregate_type="",
            aggregate_id="1",
            event_type="OrderConfirmed",
            payload={"foo": "bar"},
        )


def test_empty_aggregate_id_raises() -> None:
    with pytest.raises(OutboxInvariantError):
        OutboxEvent(
            aggregate_type="order",
            aggregate_id="",
            event_type="OrderConfirmed",
            payload={"foo": "bar"},
        )


def test_empty_event_type_raises() -> None:
    with pytest.raises(OutboxInvariantError):
        OutboxEvent(
            aggregate_type="order",
            aggregate_id="1",
            event_type="",
            payload={"foo": "bar"},
        )


def test_non_dict_payload_raises() -> None:
    with pytest.raises(OutboxInvariantError):
        OutboxEvent(
            aggregate_type="order",
            aggregate_id="1",
            event_type="OrderConfirmed",
            payload=["not", "a", "dict"],  # type: ignore[arg-type]
        )


def test_naive_occurred_at_raises() -> None:
    with pytest.raises(OutboxInvariantError):
        OutboxEvent(
            aggregate_type="order",
            aggregate_id="1",
            event_type="OrderConfirmed",
            payload={"foo": "bar"},
            occurred_at=datetime(2026, 5, 17, 12, 0, 0),
        )


def test_default_occurred_at_is_now_utc() -> None:
    before = datetime.now(UTC)
    event = OutboxEvent(
        aggregate_type="order",
        aggregate_id="1",
        event_type="OrderConfirmed",
        payload={"foo": "bar"},
    )
    after = datetime.now(UTC)
    assert event.occurred_at.tzinfo is not None
    assert before <= event.occurred_at <= after


def test_explicit_occurred_at_is_respected() -> None:
    ts = datetime(2026, 1, 1, 12, 0, 0, tzinfo=UTC)
    event = OutboxEvent(
        aggregate_type="order",
        aggregate_id="1",
        event_type="OrderConfirmed",
        payload={"foo": "bar"},
        occurred_at=ts,
    )
    assert event.occurred_at == ts


def test_mark_published_sets_timestamp_and_clears_last_error() -> None:
    event = OutboxEvent(
        aggregate_type="order",
        aggregate_id="1",
        event_type="OrderConfirmed",
        payload={"foo": "bar"},
    )
    event.record_failure("transient error")
    assert event.last_error == "transient error"

    before = datetime.now(UTC)
    event.mark_published()
    after = datetime.now(UTC)

    assert event.published_at is not None
    assert before <= event.published_at <= after
    assert event.last_error is None


def test_mark_published_on_already_published_raises() -> None:
    event = OutboxEvent(
        aggregate_type="order",
        aggregate_id="1",
        event_type="OrderConfirmed",
        payload={"foo": "bar"},
    )
    event.mark_published()
    with pytest.raises(OutboxStateError):
        event.mark_published()


def test_record_failure_increments_attempts_and_stores_error() -> None:
    event = OutboxEvent(
        aggregate_type="order",
        aggregate_id="1",
        event_type="OrderConfirmed",
        payload={"foo": "bar"},
    )
    event.record_failure("connection refused")
    event.record_failure("connection refused")

    assert event.dispatch_attempts == 2
    assert event.last_error == "connection refused"


def test_record_failure_on_published_raises() -> None:
    event = OutboxEvent(
        aggregate_type="order",
        aggregate_id="1",
        event_type="OrderConfirmed",
        payload={"foo": "bar"},
    )
    event.mark_published()
    with pytest.raises(OutboxStateError):
        event.record_failure("won't be recorded")


def test_record_failure_with_empty_message_raises() -> None:
    event = OutboxEvent(
        aggregate_type="order",
        aggregate_id="1",
        event_type="OrderConfirmed",
        payload={"foo": "bar"},
    )
    with pytest.raises(OutboxInvariantError):
        event.record_failure("")


def test_enqueue_event_persists_with_assigned_id(session: Session) -> None:
    event = enqueue_event(
        session,
        aggregate_type="order",
        aggregate_id="42",
        event_type="OrderConfirmed",
        payload={"order_id": 42, "total": "10.00"},
    )
    session.commit()

    assert isinstance(event.id, UUID)
    assert event.aggregate_id == "42"
    assert event.event_type == "OrderConfirmed"


def test_payload_roundtrip_preserves_nested_types(session: Session) -> None:
    payload = {
        "str": "hello",
        "int": 42,
        "float": 3.14,
        "bool_true": True,
        "bool_false": False,
        "none": None,
        "list": [1, 2, "three", False],
        "nested": {"inner_key": "inner_value", "deeper": [{"a": 1}]},
    }
    event = enqueue_event(
        session,
        aggregate_type="order",
        aggregate_id="1",
        event_type="OrderConfirmed",
        payload=payload,
    )
    session.commit()
    event_id = event.id
    session.expire_all()

    reloaded = session.get(OutboxEvent, event_id)
    assert reloaded is not None
    assert reloaded.payload == payload
    assert reloaded.payload["int"] == 42
    assert reloaded.payload["bool_true"] is True
    assert reloaded.payload["bool_false"] is False
    assert reloaded.payload["none"] is None
    assert reloaded.payload["list"] == [1, 2, "three", False]
    assert reloaded.payload["nested"]["deeper"][0]["a"] == 1


def test_load_unpublished_events_returns_only_unpublished_ordered(session: Session) -> None:
    base = datetime(2026, 5, 17, 12, 0, 0, tzinfo=UTC)
    e_middle = enqueue_event(
        session,
        aggregate_type="order",
        aggregate_id="1",
        event_type="OrderConfirmed",
        payload={"n": 1},
    )
    e_middle.occurred_at = base + timedelta(seconds=10)

    e_first = enqueue_event(
        session,
        aggregate_type="order",
        aggregate_id="2",
        event_type="OrderConfirmed",
        payload={"n": 2},
    )
    e_first.occurred_at = base

    e_last = enqueue_event(
        session,
        aggregate_type="order",
        aggregate_id="3",
        event_type="OrderConfirmed",
        payload={"n": 3},
    )
    e_last.occurred_at = base + timedelta(seconds=20)

    e_first.mark_published()
    session.flush()

    unpublished = load_unpublished_events(session)

    assert [e.aggregate_id for e in unpublished] == ["1", "3"]
    assert all(e.published_at is None for e in unpublished)


def test_count_unpublished_events(session: Session) -> None:
    assert count_unpublished_events(session) == 0

    e1 = enqueue_event(
        session,
        aggregate_type="order",
        aggregate_id="1",
        event_type="OrderConfirmed",
        payload={},
    )
    enqueue_event(
        session,
        aggregate_type="order",
        aggregate_id="2",
        event_type="OrderConfirmed",
        payload={},
    )
    enqueue_event(
        session,
        aggregate_type="order",
        aggregate_id="3",
        event_type="OrderConfirmed",
        payload={},
    )
    session.flush()
    assert count_unpublished_events(session) == 3

    e1.mark_published()
    session.flush()
    assert count_unpublished_events(session) == 2
