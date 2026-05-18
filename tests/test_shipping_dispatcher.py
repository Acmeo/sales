from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from uuid import UUID, uuid4

import httpx
import pytest
import respx
from httpx import Response
from sqlmodel import Session, select

from sales.order import Order, OrderItem, OrderStatus
from sales.outbox import OutboxEvent
from sales.shipping_dispatcher import (
    DispatchResult,
    ShippingDispatcherInvariantError,
    process_confirmed_order,
    process_pending_shipments_batch,
)


def _carrier_ok(
    tracking: str = "TRK-X",
    reference: str = "carrier-ref-x",
    eta: str = "2026-05-25T10:00:00+00:00",
) -> Response:
    return Response(
        200,
        json={
            "tracking_number": tracking,
            "carrier_reference": reference,
            "estimated_delivery_at": eta,
        },
    )


def _build_confirmed_order(
    session: Session,
    *,
    customer_id: str | None = None,
    product_id: str | None = None,
    created_at: datetime | None = None,
    confirmed_at: datetime | None = None,
) -> Order:
    cust = customer_id or f"cust-{uuid4()}"
    prod = product_id or f"prod-{uuid4()}"
    when = created_at or datetime.now(UTC)
    order = Order(
        customer_id=cust,
        status=OrderStatus.CONFIRMED,
        subtotal=Decimal("100.00"),
        tax=Decimal("21.00"),
        total=Decimal("121.00"),
        created_at=when,
        confirmed_at=confirmed_at or when,
    )
    order.items.append(
        OrderItem(
            order_id=order.id,
            product_id=prod,
            product_name="Widget",
            quantity=2,
            unit_price=Decimal("50.00"),
        )
    )
    session.add(order)
    session.commit()
    return order


# --- Happy path ---


def test_process_confirmed_order_with_carrier_success_arranges_shipping(
    http_client_settings: None, session: Session
) -> None:
    order = _build_confirmed_order(session, customer_id="cust-1")
    with respx.mock(base_url="http://shipping.test") as router:
        router.post("/v1/shipments").mock(return_value=_carrier_ok("TRK-001", "ref-001"))
        result = process_confirmed_order(session, order)

    assert result == DispatchResult.SHIPPED

    session.expire_all()
    db_order = session.exec(select(Order).where(Order.id == order.id)).one()
    assert db_order.shipping_arranged_at is not None
    assert db_order.shipping_tracking_number == "TRK-001"
    # Status remains CONFIRMED; shipping is a sub-state.
    assert db_order.status == OrderStatus.CONFIRMED

    events = list(session.exec(select(OutboxEvent)))
    assert len(events) == 1
    event = events[0]
    assert event.event_type == "ShippingArranged"
    assert event.aggregate_type == "Order"
    assert event.aggregate_id == str(order.id)
    payload = event.payload
    assert payload["order_id"] == str(order.id)
    assert payload["customer_id"] == "cust-1"
    assert payload["tracking_number"] == "TRK-001"
    assert payload["carrier_reference"] == "ref-001"
    parsed_eta = datetime.fromisoformat(payload["estimated_delivery_at"])
    assert isinstance(parsed_eta, datetime)
    parsed_arr = datetime.fromisoformat(payload["arranged_at"])
    assert parsed_arr.tzinfo is not None


def test_process_confirmed_order_uses_order_id_as_idempotency_key(
    http_client_settings: None, session: Session
) -> None:
    order = _build_confirmed_order(session)
    with respx.mock(base_url="http://shipping.test") as router:
        route = router.post("/v1/shipments").mock(return_value=_carrier_ok())
        process_confirmed_order(session, order)

    request = route.calls.last.request
    assert request.headers["Idempotency-Key"] == str(order.id)
    body = json.loads(request.content)
    assert body["order_id"] == str(order.id)


# --- Pending retry ---


def _assert_order_unchanged_no_shipping(session: Session, order_id: UUID) -> None:
    session.expire_all()
    db_order = session.exec(select(Order).where(Order.id == order_id)).one()
    assert db_order.status == OrderStatus.CONFIRMED
    assert db_order.shipping_arranged_at is None
    assert db_order.shipping_tracking_number is None
    assert list(session.exec(select(OutboxEvent))) == []


def test_process_confirmed_order_with_carrier_unavailable_leaves_pending(
    http_client_settings: None, session: Session
) -> None:
    order = _build_confirmed_order(session)
    with respx.mock(base_url="http://shipping.test") as router:
        router.post("/v1/shipments").mock(return_value=Response(503))
        result = process_confirmed_order(session, order)
    assert result == DispatchResult.PENDING_RETRY
    _assert_order_unchanged_no_shipping(session, order.id)


def test_process_confirmed_order_with_carrier_timeout_leaves_pending(
    http_client_settings: None, session: Session
) -> None:
    order = _build_confirmed_order(session)
    with respx.mock(base_url="http://shipping.test") as router:
        router.post("/v1/shipments").mock(side_effect=httpx.TimeoutException("timeout"))
        result = process_confirmed_order(session, order)
    assert result == DispatchResult.PENDING_RETRY
    _assert_order_unchanged_no_shipping(session, order.id)


def test_process_confirmed_order_with_carrier_protocol_error_leaves_pending(
    http_client_settings: None, session: Session
) -> None:
    order = _build_confirmed_order(session)
    with respx.mock(base_url="http://shipping.test") as router:
        router.post("/v1/shipments").mock(return_value=Response(200, json={"unexpected": "shape"}))
        result = process_confirmed_order(session, order)
    assert result == DispatchResult.PENDING_RETRY
    _assert_order_unchanged_no_shipping(session, order.id)


# --- Preconditions ---


def test_process_confirmed_order_rejects_pending_order(
    http_client_settings: None, session: Session
) -> None:
    order = Order(
        customer_id="c",
        status=OrderStatus.PENDING,
        subtotal=Decimal("10.00"),
        tax=Decimal("0.00"),
        total=Decimal("10.00"),
    )
    session.add(order)
    session.commit()

    with respx.mock(base_url="http://shipping.test", assert_all_called=False) as router:
        route = router.post("/v1/shipments")
        with pytest.raises(ShippingDispatcherInvariantError):
            process_confirmed_order(session, order)
    assert not route.called


def test_process_confirmed_order_rejects_cancelled_order(
    http_client_settings: None, session: Session
) -> None:
    order = _build_confirmed_order(session)
    order.cancel()
    session.commit()

    with respx.mock(base_url="http://shipping.test", assert_all_called=False) as router:
        route = router.post("/v1/shipments")
        with pytest.raises(ShippingDispatcherInvariantError):
            process_confirmed_order(session, order)
    assert not route.called


def test_process_confirmed_order_rejects_already_arranged(
    http_client_settings: None, session: Session
) -> None:
    order = _build_confirmed_order(session)
    order.arrange_shipping("TRK-PREV")
    session.commit()

    with respx.mock(base_url="http://shipping.test", assert_all_called=False) as router:
        route = router.post("/v1/shipments")
        with pytest.raises(ShippingDispatcherInvariantError):
            process_confirmed_order(session, order)
    assert not route.called


# --- Batch ---


def test_process_pending_shipments_batch_processes_all_eligible(
    http_client_settings: None, session: Session
) -> None:
    base = datetime.now(UTC)
    for i in range(3):
        _build_confirmed_order(session, created_at=base + timedelta(seconds=i))

    with respx.mock(base_url="http://shipping.test") as router:
        router.post("/v1/shipments").mock(return_value=_carrier_ok())
        results = process_pending_shipments_batch(session)

    assert results == [DispatchResult.SHIPPED, DispatchResult.SHIPPED, DispatchResult.SHIPPED]
    session.expire_all()
    arranged = list(
        session.exec(select(Order).where(Order.shipping_arranged_at.is_not(None)))  # type: ignore[union-attr]
    )
    assert len(arranged) == 3


def test_process_pending_shipments_batch_respects_batch_size(
    http_client_settings: None, session: Session
) -> None:
    base = datetime.now(UTC)
    for i in range(5):
        _build_confirmed_order(session, created_at=base + timedelta(seconds=i))

    with respx.mock(base_url="http://shipping.test") as router:
        router.post("/v1/shipments").mock(return_value=_carrier_ok())
        results = process_pending_shipments_batch(session, batch_size=2)

    assert len(results) == 2
    session.expire_all()
    arranged = list(
        session.exec(select(Order).where(Order.shipping_arranged_at.is_not(None)))  # type: ignore[union-attr]
    )
    not_arranged = list(
        session.exec(
            select(Order)
            .where(Order.status == OrderStatus.CONFIRMED)
            .where(Order.shipping_arranged_at.is_(None))  # type: ignore[union-attr]
        )
    )
    assert len(arranged) == 2
    assert len(not_arranged) == 3


def test_process_pending_shipments_batch_returns_empty_when_no_eligible(
    http_client_settings: None, session: Session
) -> None:
    with respx.mock(base_url="http://shipping.test", assert_all_called=False) as router:
        route = router.post("/v1/shipments")
        results = process_pending_shipments_batch(session)
    assert results == []
    assert not route.called


def test_process_pending_shipments_batch_ignores_pending_and_cancelled_orders(
    http_client_settings: None, session: Session
) -> None:
    base = datetime.now(UTC)
    confirmed = _build_confirmed_order(session, created_at=base)

    pending_order = Order(
        customer_id="c",
        status=OrderStatus.PENDING,
        subtotal=Decimal("10.00"),
        tax=Decimal("0.00"),
        total=Decimal("10.00"),
        created_at=base + timedelta(seconds=1),
    )
    session.add(pending_order)

    to_cancel = _build_confirmed_order(session, created_at=base + timedelta(seconds=2))
    to_cancel.cancel()
    session.commit()

    with respx.mock(base_url="http://shipping.test") as router:
        router.post("/v1/shipments").mock(return_value=_carrier_ok())
        results = process_pending_shipments_batch(session)

    assert results == [DispatchResult.SHIPPED]
    session.expire_all()
    db_confirmed = session.exec(select(Order).where(Order.id == confirmed.id)).one()
    assert db_confirmed.shipping_arranged_at is not None
    db_cancelled = session.exec(select(Order).where(Order.id == to_cancel.id)).one()
    assert db_cancelled.shipping_arranged_at is None


def test_process_pending_shipments_batch_ignores_already_arranged_orders(
    http_client_settings: None, session: Session
) -> None:
    base = datetime.now(UTC)
    already = _build_confirmed_order(session, created_at=base)
    already.arrange_shipping("TRK-OLD")
    session.commit()

    pending_one = _build_confirmed_order(session, created_at=base + timedelta(seconds=1))

    with respx.mock(base_url="http://shipping.test") as router:
        router.post("/v1/shipments").mock(return_value=_carrier_ok("TRK-NEW"))
        results = process_pending_shipments_batch(session)

    assert results == [DispatchResult.SHIPPED]
    session.expire_all()
    db_already = session.exec(select(Order).where(Order.id == already.id)).one()
    assert db_already.shipping_tracking_number == "TRK-OLD"
    db_new = session.exec(select(Order).where(Order.id == pending_one.id)).one()
    assert db_new.shipping_tracking_number == "TRK-NEW"


def test_process_pending_shipments_batch_processes_in_created_at_order(
    http_client_settings: None, session: Session
) -> None:
    base = datetime.now(UTC)
    mid = _build_confirmed_order(session, created_at=base + timedelta(seconds=10))
    oldest = _build_confirmed_order(session, created_at=base)
    newest = _build_confirmed_order(session, created_at=base + timedelta(seconds=20))

    seen_keys: list[str] = []
    with respx.mock(base_url="http://shipping.test") as router:

        def _record(request: httpx.Request) -> Response:
            seen_keys.append(request.headers["Idempotency-Key"])
            return _carrier_ok()

        router.post("/v1/shipments").mock(side_effect=_record)
        process_pending_shipments_batch(session)

    assert seen_keys == [str(oldest.id), str(mid.id), str(newest.id)]


# --- End-to-end ---


def test_full_lifecycle_from_place_order_to_shipped(
    http_client_settings: None, session: Session
) -> None:
    """place_order (happy path) -> dispatcher -> order is shipped."""
    from sales.place_order import OrderRequestItem, place_order

    customer_id = uuid4()
    product_id = uuid4()
    with respx.mock(assert_all_called=True) as router:
        router.post("http://identity.test/v1/sessions/validate").mock(
            return_value=Response(
                200,
                json={
                    "customer_id": str(customer_id),
                    "email": "user@example.com",
                    "country_code": "ES",
                },
            )
        )
        router.get("http://catalog.test/v1/prices").mock(
            return_value=Response(
                200,
                json={
                    "prices": [
                        {
                            "product_id": str(product_id),
                            "product_name": "Widget",
                            "amount": "50.00",
                            "currency": "EUR",
                        }
                    ]
                },
            )
        )
        router.get("http://catalog.test/v1/availability").mock(
            return_value=Response(
                200,
                json={"availability": [{"product_id": str(product_id), "available": 10}]},
            )
        )
        router.post("http://payments.test/v1/authorizations").mock(
            return_value=Response(
                200,
                json={
                    "authorization_id": str(uuid4()),
                    "status": "authorized",
                    "reference": "ref-e2e",
                },
            )
        )
        router.post("http://shipping.test/v1/shipments").mock(
            return_value=_carrier_ok("TRK-LIFECYCLE", "ref-lifecycle")
        )

        order = place_order(
            session=session,
            session_token="tok",
            items=[OrderRequestItem(product_id=str(product_id), quantity=2)],
            payment_method_token="pm-tok",
        )

        assert order.status == OrderStatus.CONFIRMED
        # Re-load from DB for the dispatcher (place_order returned the
        # in-memory object); calling the dispatcher with that same object
        # is fine, the session is the same.
        result = process_confirmed_order(session, order)

    assert result == DispatchResult.SHIPPED

    session.expire_all()
    db_order = session.exec(select(Order).where(Order.id == order.id)).one()
    assert db_order.status == OrderStatus.CONFIRMED
    assert db_order.shipping_arranged_at is not None
    assert db_order.shipping_tracking_number == "TRK-LIFECYCLE"

    # Outbox has both OrderConfirmed (from place_order) and ShippingArranged.
    events = list(session.exec(select(OutboxEvent).order_by(OutboxEvent.occurred_at)))  # type: ignore[arg-type]
    event_types = [e.event_type for e in events]
    assert "OrderConfirmed" in event_types
    assert "ShippingArranged" in event_types
