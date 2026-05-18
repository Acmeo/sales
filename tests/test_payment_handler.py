from __future__ import annotations

from datetime import UTC, datetime, timedelta
from decimal import Decimal
from uuid import UUID, uuid4

import httpx
import pytest
import respx
from httpx import Response
from sqlmodel import Session, select

from sales.inventory_reservation import InventoryReservation, ReservationStatus
from sales.order import Order, OrderItem, OrderStatus
from sales.outbox import OutboxEvent
from sales.payment_handler import (
    PaymentHandlerInvariantError,
    ProcessResult,
    process_pending_payment,
    process_pending_payments_batch,
)
from sales.payment_record import PaymentRecord, PaymentStatus
from sales.place_order import OrderRequestItem, place_order


def _gateway_success_response(reference: str = "gw_ref_handler") -> Response:
    return Response(
        200,
        json={
            "authorization_id": str(uuid4()),
            "status": "authorized",
            "reference": reference,
        },
    )


def _build_pending_order(
    session: Session,
    *,
    customer_id: str | None = None,
    product_id: str | None = None,
    amount: Decimal = Decimal("121.00"),
    currency: str = "EUR",
    payment_method_token: str = "pm-tok",
    created_at: datetime | None = None,
) -> PaymentRecord:
    """Create one PENDING order with one reservation and one payment.

    Bypasses the place_order orchestrator so tests can prepare scenarios
    that simulate a crashed first-transaction commit without re-mocking
    every collaborator. Commits the rows.
    """
    cust = customer_id or f"cust-{uuid4()}"
    prod = product_id or f"prod-{uuid4()}"
    when = created_at or datetime.now(UTC)
    order = Order(
        customer_id=cust,
        status=OrderStatus.PENDING,
        subtotal=amount,
        tax=Decimal("0.00"),
        total=amount,
        created_at=when,
    )
    order.items.append(
        OrderItem(
            order_id=order.id,
            product_id=prod,
            product_name="Widget",
            quantity=1,
            unit_price=amount,
        )
    )
    session.add(order)
    session.flush()
    reservation = InventoryReservation(
        order_id=order.id,
        product_id=prod,
        quantity=1,
        status=ReservationStatus.PENDING,
        created_at=when,
        expires_at=when + timedelta(minutes=15),
    )
    session.add(reservation)
    payment = PaymentRecord(
        order_id=order.id,
        amount=amount,
        currency=currency,
        payment_method_token=payment_method_token,
        status=PaymentStatus.PENDING,
        created_at=when,
    )
    session.add(payment)
    session.commit()
    return payment


def test_process_pending_payment_with_gateway_success_transitions_to_confirmed(
    http_client_settings: None, session: Session
) -> None:
    payment = _build_pending_order(session)
    with respx.mock(base_url="http://payments.test") as router:
        router.post("/v1/authorizations").mock(
            return_value=_gateway_success_response("ref-handler-1")
        )
        result = process_pending_payment(session, payment)

    assert result == ProcessResult.CONFIRMED

    session.expire_all()
    db_payment = session.exec(select(PaymentRecord).where(PaymentRecord.id == payment.id)).one()
    assert db_payment.status == PaymentStatus.AUTHORIZED
    assert db_payment.gateway_reference == "ref-handler-1"
    assert db_payment.authorized_at is not None

    db_order = session.exec(select(Order).where(Order.id == payment.order_id)).one()
    assert db_order.status == OrderStatus.CONFIRMED
    assert db_order.confirmed_at is not None

    reservations = list(
        session.exec(
            select(InventoryReservation).where(InventoryReservation.order_id == payment.order_id)
        )
    )
    assert reservations
    assert all(r.status == ReservationStatus.CONFIRMED for r in reservations)

    events = list(session.exec(select(OutboxEvent)))
    assert len(events) == 1
    assert events[0].event_type == "OrderConfirmed"
    assert events[0].aggregate_id == str(payment.order_id)


def test_process_pending_payment_uses_payment_id_as_idempotency_key(
    http_client_settings: None, session: Session
) -> None:
    payment = _build_pending_order(session)
    with respx.mock(base_url="http://payments.test") as router:
        route = router.post("/v1/authorizations").mock(return_value=_gateway_success_response())
        process_pending_payment(session, payment)

    request = route.calls.last.request
    assert request.headers["Idempotency-Key"] == str(payment.id)


def test_process_pending_payment_with_gateway_decline_compensates(
    http_client_settings: None, session: Session
) -> None:
    payment = _build_pending_order(session)
    with respx.mock(base_url="http://payments.test") as router:
        router.post("/v1/authorizations").mock(
            return_value=Response(402, json={"status": "declined", "reason": "insufficient_funds"})
        )
        result = process_pending_payment(session, payment)

    assert result == ProcessResult.CANCELLED

    session.expire_all()
    db_payment = session.exec(select(PaymentRecord).where(PaymentRecord.id == payment.id)).one()
    assert db_payment.status == PaymentStatus.FAILED
    assert db_payment.failure_reason == "insufficient_funds"
    assert db_payment.failed_at is not None

    db_order = session.exec(select(Order).where(Order.id == payment.order_id)).one()
    assert db_order.status == OrderStatus.CANCELLED
    assert db_order.cancelled_at is not None

    reservations = list(
        session.exec(
            select(InventoryReservation).where(InventoryReservation.order_id == payment.order_id)
        )
    )
    assert reservations
    assert all(r.status == ReservationStatus.RELEASED for r in reservations)

    events = list(session.exec(select(OutboxEvent)))
    assert len(events) == 1
    event = events[0]
    assert event.event_type == "OrderCancelled"
    payload = event.payload
    assert payload["reason"] == "payment_declined"
    assert payload["decline_reason"] == "insufficient_funds"


def _assert_pending_unchanged(session: Session, payment_id: UUID, order_id: UUID) -> None:
    session.expire_all()
    db_payment = session.exec(select(PaymentRecord).where(PaymentRecord.id == payment_id)).one()
    assert db_payment.status == PaymentStatus.PENDING
    assert db_payment.gateway_reference is None
    assert db_payment.failure_reason is None

    db_order = session.exec(select(Order).where(Order.id == order_id)).one()
    assert db_order.status == OrderStatus.PENDING

    reservations = list(
        session.exec(select(InventoryReservation).where(InventoryReservation.order_id == order_id))
    )
    assert all(r.status == ReservationStatus.PENDING for r in reservations)

    assert list(session.exec(select(OutboxEvent))) == []


def test_process_pending_payment_with_gateway_unavailable_leaves_pending(
    http_client_settings: None, session: Session
) -> None:
    payment = _build_pending_order(session)
    with respx.mock(base_url="http://payments.test") as router:
        router.post("/v1/authorizations").mock(return_value=Response(503))
        result = process_pending_payment(session, payment)

    assert result == ProcessResult.PENDING_RETRY
    _assert_pending_unchanged(session, payment.id, payment.order_id)


def test_process_pending_payment_with_gateway_timeout_leaves_pending(
    http_client_settings: None, session: Session
) -> None:
    payment = _build_pending_order(session)
    with respx.mock(base_url="http://payments.test") as router:
        router.post("/v1/authorizations").mock(side_effect=httpx.TimeoutException("timeout"))
        result = process_pending_payment(session, payment)

    assert result == ProcessResult.PENDING_RETRY
    _assert_pending_unchanged(session, payment.id, payment.order_id)


def test_process_pending_payment_with_gateway_protocol_error_leaves_pending(
    http_client_settings: None, session: Session
) -> None:
    payment = _build_pending_order(session)
    with respx.mock(base_url="http://payments.test") as router:
        router.post("/v1/authorizations").mock(
            return_value=Response(200, json={"unexpected": "shape"})
        )
        result = process_pending_payment(session, payment)

    assert result == ProcessResult.PENDING_RETRY
    _assert_pending_unchanged(session, payment.id, payment.order_id)


def test_process_pending_payment_rejects_non_pending_payment(
    http_client_settings: None, session: Session
) -> None:
    payment = _build_pending_order(session)
    payment.authorize("ref-already")
    session.commit()

    with respx.mock(base_url="http://payments.test", assert_all_called=False) as router:
        gateway_route = router.post("/v1/authorizations")
        with pytest.raises(PaymentHandlerInvariantError):
            process_pending_payment(session, payment)

    assert not gateway_route.called


def test_process_pending_payment_rejects_failed_payment(
    http_client_settings: None, session: Session
) -> None:
    payment = _build_pending_order(session)
    payment.fail("already declined")
    session.commit()

    with respx.mock(base_url="http://payments.test", assert_all_called=False) as router:
        gateway_route = router.post("/v1/authorizations")
        with pytest.raises(PaymentHandlerInvariantError):
            process_pending_payment(session, payment)

    assert not gateway_route.called


def test_process_pending_payment_rejects_orphan_payment_missing_order(
    http_client_settings: None, session: Session
) -> None:
    payment = PaymentRecord(
        order_id=uuid4(),
        amount=Decimal("10.00"),
        currency="EUR",
        payment_method_token="pm-tok",
        status=PaymentStatus.PENDING,
    )
    # Don't persist; the handler should fail at the missing-order lookup
    # regardless of whether the row was committed. The check is on the DB
    # state, so we need the payment loaded — emulate by setting up a stub
    # via the session without an order row.
    with respx.mock(base_url="http://payments.test", assert_all_called=False) as router:
        gateway_route = router.post("/v1/authorizations")
        with pytest.raises(PaymentHandlerInvariantError):
            process_pending_payment(session, payment)

    assert not gateway_route.called


def test_process_pending_payment_rejects_payment_without_reservations(
    http_client_settings: None, session: Session
) -> None:
    # Create an order + payment but no reservation.
    order = Order(
        customer_id="cust-x",
        status=OrderStatus.PENDING,
        subtotal=Decimal("10.00"),
        tax=Decimal("0.00"),
        total=Decimal("10.00"),
    )
    session.add(order)
    session.flush()
    payment = PaymentRecord(
        order_id=order.id,
        amount=Decimal("10.00"),
        currency="EUR",
        payment_method_token="pm-tok",
        status=PaymentStatus.PENDING,
    )
    session.add(payment)
    session.commit()

    with respx.mock(base_url="http://payments.test", assert_all_called=False) as router:
        gateway_route = router.post("/v1/authorizations")
        with pytest.raises(PaymentHandlerInvariantError):
            process_pending_payment(session, payment)

    assert not gateway_route.called


def test_process_pending_payments_batch_processes_all_pending(
    http_client_settings: None, session: Session
) -> None:
    base_time = datetime.now(UTC)
    payments = [
        _build_pending_order(session, created_at=base_time + timedelta(seconds=i)) for i in range(3)
    ]
    assert len(payments) == 3

    with respx.mock(base_url="http://payments.test") as router:
        router.post("/v1/authorizations").mock(return_value=_gateway_success_response())
        results = process_pending_payments_batch(session)

    assert results == [
        ProcessResult.CONFIRMED,
        ProcessResult.CONFIRMED,
        ProcessResult.CONFIRMED,
    ]
    session.expire_all()
    db_payments = list(session.exec(select(PaymentRecord)))
    assert len(db_payments) == 3
    assert all(p.status == PaymentStatus.AUTHORIZED for p in db_payments)


def test_process_pending_payments_batch_respects_batch_size(
    http_client_settings: None, session: Session
) -> None:
    base_time = datetime.now(UTC)
    for i in range(5):
        _build_pending_order(session, created_at=base_time + timedelta(seconds=i))

    with respx.mock(base_url="http://payments.test") as router:
        router.post("/v1/authorizations").mock(return_value=_gateway_success_response())
        results = process_pending_payments_batch(session, batch_size=2)

    assert len(results) == 2
    assert all(r == ProcessResult.CONFIRMED for r in results)

    session.expire_all()
    confirmed = list(
        session.exec(select(PaymentRecord).where(PaymentRecord.status == PaymentStatus.AUTHORIZED))
    )
    pending = list(
        session.exec(select(PaymentRecord).where(PaymentRecord.status == PaymentStatus.PENDING))
    )
    assert len(confirmed) == 2
    assert len(pending) == 3


def test_process_pending_payments_batch_returns_empty_when_no_pending(
    http_client_settings: None, session: Session
) -> None:
    with respx.mock(base_url="http://payments.test", assert_all_called=False) as router:
        gateway_route = router.post("/v1/authorizations")
        results = process_pending_payments_batch(session)

    assert results == []
    assert not gateway_route.called


def test_process_pending_payments_batch_ignores_authorized_and_failed(
    http_client_settings: None, session: Session
) -> None:
    base_time = datetime.now(UTC)
    p_pending = _build_pending_order(session, created_at=base_time)
    p_to_authorize = _build_pending_order(session, created_at=base_time + timedelta(seconds=1))
    p_to_fail = _build_pending_order(session, created_at=base_time + timedelta(seconds=2))

    p_to_authorize.authorize("ref-already")
    p_to_fail.fail("already declined")
    session.commit()

    with respx.mock(base_url="http://payments.test") as router:
        router.post("/v1/authorizations").mock(return_value=_gateway_success_response())
        results = process_pending_payments_batch(session)

    assert results == [ProcessResult.CONFIRMED]
    session.expire_all()
    db_pending = session.exec(select(PaymentRecord).where(PaymentRecord.id == p_pending.id)).one()
    assert db_pending.status == PaymentStatus.AUTHORIZED
    # Pre-existing terminal payments unchanged.
    db_authorized = session.exec(
        select(PaymentRecord).where(PaymentRecord.id == p_to_authorize.id)
    ).one()
    assert db_authorized.status == PaymentStatus.AUTHORIZED
    db_failed = session.exec(select(PaymentRecord).where(PaymentRecord.id == p_to_fail.id)).one()
    assert db_failed.status == PaymentStatus.FAILED


def test_process_pending_payments_batch_processes_in_created_at_order(
    http_client_settings: None, session: Session
) -> None:
    base_time = datetime.now(UTC)
    # Insert in non-chronological order to ensure ORDER BY is what drives selection.
    p_mid = _build_pending_order(session, created_at=base_time + timedelta(seconds=10))
    p_oldest = _build_pending_order(session, created_at=base_time)
    p_newest = _build_pending_order(session, created_at=base_time + timedelta(seconds=20))

    seen_idempotency_keys: list[str] = []
    with respx.mock(base_url="http://payments.test") as router:

        def _record(request: httpx.Request) -> Response:
            seen_idempotency_keys.append(request.headers["Idempotency-Key"])
            return _gateway_success_response()

        router.post("/v1/authorizations").mock(side_effect=_record)
        process_pending_payments_batch(session)

    assert seen_idempotency_keys == [str(p_oldest.id), str(p_mid.id), str(p_newest.id)]


def test_pending_order_from_place_order_can_be_confirmed_by_handler(
    http_client_settings: None, session: Session
) -> None:
    """End-to-end: a PENDING order left by place_order is closed by the handler."""
    from sales.clients.payment_gateway import PaymentGatewayUnavailable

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
        router.post("http://payments.test/v1/authorizations").mock(return_value=Response(503))

        with pytest.raises(PaymentGatewayUnavailable):
            place_order(
                session=session,
                session_token="tok",
                items=[OrderRequestItem(product_id=str(product_id), quantity=2)],
                payment_method_token="pm-token-e2e",
            )

    # Order is PENDING in DB. Reload it and the payment.
    session.expire_all()
    pending_payment = session.exec(
        select(PaymentRecord).where(PaymentRecord.status == PaymentStatus.PENDING)
    ).one()
    assert pending_payment.payment_method_token == "pm-token-e2e"

    # Handler runs with a now-healthy gateway and closes the order.
    with respx.mock(base_url="http://payments.test") as router:
        route = router.post("/v1/authorizations").mock(
            return_value=_gateway_success_response("ref-e2e")
        )
        result = process_pending_payment(session, pending_payment)

    assert result == ProcessResult.CONFIRMED
    # Handler must use the same idempotency_key (payment.id).
    assert route.calls.last.request.headers["Idempotency-Key"] == str(pending_payment.id)

    session.expire_all()
    final_payment = session.exec(
        select(PaymentRecord).where(PaymentRecord.id == pending_payment.id)
    ).one()
    assert final_payment.status == PaymentStatus.AUTHORIZED
    assert final_payment.gateway_reference == "ref-e2e"

    final_order = session.exec(select(Order).where(Order.id == pending_payment.order_id)).one()
    assert final_order.status == OrderStatus.CONFIRMED
