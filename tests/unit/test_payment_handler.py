from __future__ import annotations

from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from typing import Any
from uuid import UUID, uuid4

import httpx
import pytest
import respx
from httpx import Response
from sqlmodel import Session, select

from sales.models import (
    InventoryReservation,
    Order,
    OrderItem,
    OrderStatus,
    OutboxEvent,
    PaymentRecord,
    PaymentStatus,
    ReservationStatus,
)
from sales.place_order import (
    OrderRequestItem,
    PaymentHandlerInvariantError,
    ProcessResult,
    place_order,
    process_pending_payment,
    process_pending_payments_batch,
)

_ORDER_ID = "00000000-0000-0000-0000-000000000001"
_ORDER_ITEM_ID = "00000000-0000-0000-0000-000000000011"
_RESERVATION_ID = "00000000-0000-0000-0000-000000000021"
_PAYMENT_ID = "00000000-0000-0000-0000-000000000031"


# Module-level overrides give every test a pre-populated PENDING order with
# one item, one reservation, and one PENDING payment. Tests that need a
# different shape parametrize <entity>_overrides indirectly or build extra
# rows in the test body.


@pytest.fixture
def order_base() -> list[dict[str, Any]]:
    return [
        {
            "id": _ORDER_ID,
            "customer_id": "cust-1",
            "status": "PENDING",
            "subtotal": "100.00",
            "tax": "21.00",
            "total": "121.00",
            "created_at": "2026-05-17T10:00:00+00:00",
        }
    ]


@pytest.fixture
def order_item_base() -> list[dict[str, Any]]:
    return [
        {
            "id": _ORDER_ITEM_ID,
            "order_id": _ORDER_ID,
            "product_id": "prod-1",
            "product_name": "Widget",
            "quantity": 1,
            "unit_price": "121.00",
        }
    ]


@pytest.fixture
def inventory_reservation_base() -> list[dict[str, Any]]:
    return [
        {
            "id": _RESERVATION_ID,
            "order_id": _ORDER_ID,
            "product_id": "prod-1",
            "quantity": 1,
            "status": "PENDING",
            "created_at": "2026-05-17T10:00:00+00:00",
            "expires_at": "2026-05-17T10:15:00+00:00",
        }
    ]


@pytest.fixture
def payment_record_base() -> list[dict[str, Any]]:
    return [
        {
            "id": _PAYMENT_ID,
            "order_id": _ORDER_ID,
            "amount": "121.00",
            "currency": "EUR",
            "payment_method_token": "pm-tok",
            "status": "PENDING",
            "created_at": "2026-05-17T10:00:00+00:00",
        }
    ]


@pytest.fixture
def add_pending_order(session: Session) -> Callable[..., PaymentRecord]:
    """Append an additional PENDING order with one reservation and payment."""

    def _add(*, created_at: datetime | None = None) -> PaymentRecord:
        when = created_at or datetime.now(UTC)
        order = Order(
            customer_id=f"cust-{uuid4()}",
            status=OrderStatus.PENDING,
            subtotal=Decimal("100.00"),
            tax=Decimal("21.00"),
            total=Decimal("121.00"),
            created_at=when,
        )
        order.items.append(
            OrderItem(
                order_id=order.id,
                product_id=f"prod-{uuid4()}",
                product_name="Widget",
                quantity=1,
                unit_price=Decimal("121.00"),
            )
        )
        session.add(order)
        session.flush()
        reservation = InventoryReservation(
            order_id=order.id,
            product_id=order.items[0].product_id,
            quantity=1,
            status=ReservationStatus.PENDING,
            created_at=when,
            expires_at=when + timedelta(minutes=15),
        )
        session.add(reservation)
        payment = PaymentRecord(
            order_id=order.id,
            amount=Decimal("121.00"),
            currency="EUR",
            payment_method_token="pm-tok",
            status=PaymentStatus.PENDING,
            created_at=when,
        )
        session.add(payment)
        session.commit()
        return payment

    return _add


@pytest.fixture
def default_payment(session: Session) -> PaymentRecord:
    return session.exec(select(PaymentRecord).where(PaymentRecord.id == UUID(_PAYMENT_ID))).one()


def test_process_pending_payment_with_gateway_success_transitions_to_confirmed(
    http_client_settings: None,
    session: Session,
    mount_payment_success: Callable[..., None],
    default_payment: PaymentRecord,
) -> None:
    payment = default_payment
    mount_payment_success(reference="ref-handler-1")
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
    assert events[0].entity_id == str(payment.order_id)


def test_process_pending_payment_uses_payment_id_as_idempotency_key(
    http_client_settings: None,
    session: Session,
    mount_payment_success: Callable[..., None],
    respx_router: respx.MockRouter,
    default_payment: PaymentRecord,
) -> None:
    payment = default_payment
    mount_payment_success()
    process_pending_payment(session, payment)

    gateway_calls = [c for c in respx_router.calls if "/v1/authorizations" in str(c.request.url)]
    assert gateway_calls
    assert gateway_calls[-1].request.headers["Idempotency-Key"] == str(payment.id)


def test_process_pending_payment_with_gateway_decline_compensates(
    http_client_settings: None,
    session: Session,
    mount_payment_declined: Callable[..., None],
    default_payment: PaymentRecord,
) -> None:
    payment = default_payment
    mount_payment_declined(reason="insufficient_funds")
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


def test_process_pending_payment_with_gateway_unavailable_leaves_pending(
    http_client_settings: None,
    session: Session,
    mount_payment_unavailable: Callable[[], None],
    default_payment: PaymentRecord,
) -> None:
    payment = default_payment
    mount_payment_unavailable()
    result = process_pending_payment(session, payment)

    assert result == ProcessResult.PENDING_RETRY

    session.expire_all()
    db_payment = session.exec(select(PaymentRecord).where(PaymentRecord.id == payment.id)).one()
    assert db_payment.status == PaymentStatus.PENDING
    assert db_payment.gateway_reference is None
    assert db_payment.failure_reason is None
    db_order = session.exec(select(Order).where(Order.id == payment.order_id)).one()
    assert db_order.status == OrderStatus.PENDING
    reservations = list(
        session.exec(
            select(InventoryReservation).where(InventoryReservation.order_id == payment.order_id)
        )
    )
    assert all(r.status == ReservationStatus.PENDING for r in reservations)
    assert list(session.exec(select(OutboxEvent))) == []


def test_process_pending_payment_with_gateway_timeout_leaves_pending(
    http_client_settings: None,
    session: Session,
    respx_router: respx.MockRouter,
    default_payment: PaymentRecord,
) -> None:
    payment = default_payment
    respx_router.post("http://payments.test/v1/authorizations").mock(
        side_effect=httpx.TimeoutException("timeout")
    )
    result = process_pending_payment(session, payment)

    assert result == ProcessResult.PENDING_RETRY

    session.expire_all()
    db_payment = session.exec(select(PaymentRecord).where(PaymentRecord.id == payment.id)).one()
    assert db_payment.status == PaymentStatus.PENDING
    db_order = session.exec(select(Order).where(Order.id == payment.order_id)).one()
    assert db_order.status == OrderStatus.PENDING
    assert list(session.exec(select(OutboxEvent))) == []


def test_process_pending_payment_with_gateway_protocol_error_leaves_pending(
    http_client_settings: None,
    session: Session,
    mount_payment_protocol_error: Callable[[], None],
    default_payment: PaymentRecord,
) -> None:
    payment = default_payment
    mount_payment_protocol_error()
    result = process_pending_payment(session, payment)

    assert result == ProcessResult.PENDING_RETRY

    session.expire_all()
    db_payment = session.exec(select(PaymentRecord).where(PaymentRecord.id == payment.id)).one()
    assert db_payment.status == PaymentStatus.PENDING
    db_order = session.exec(select(Order).where(Order.id == payment.order_id)).one()
    assert db_order.status == OrderStatus.PENDING
    assert list(session.exec(select(OutboxEvent))) == []


@pytest.mark.parametrize(
    "payment_record_overrides",
    [
        [
            {
                "id": _PAYMENT_ID,
                "status": "AUTHORIZED",
                "gateway_reference": "ref-already",
                "authorized_at": "2026-05-17T10:05:00+00:00",
            }
        ]
    ],
    indirect=True,
)
def test_process_pending_payment_rejects_non_pending_payment(
    http_client_settings: None,
    session: Session,
    respx_router: respx.MockRouter,
    default_payment: PaymentRecord,
) -> None:
    payment = default_payment
    with pytest.raises(PaymentHandlerInvariantError):
        process_pending_payment(session, payment)

    gateway_calls = [c for c in respx_router.calls if "/v1/authorizations" in str(c.request.url)]
    assert not gateway_calls


@pytest.mark.parametrize(
    "payment_record_overrides",
    [
        [
            {
                "id": _PAYMENT_ID,
                "status": "FAILED",
                "failure_reason": "already declined",
                "failed_at": "2026-05-17T10:05:00+00:00",
            }
        ]
    ],
    indirect=True,
)
def test_process_pending_payment_rejects_failed_payment(
    http_client_settings: None,
    session: Session,
    respx_router: respx.MockRouter,
    default_payment: PaymentRecord,
) -> None:
    payment = default_payment
    with pytest.raises(PaymentHandlerInvariantError):
        process_pending_payment(session, payment)

    gateway_calls = [c for c in respx_router.calls if "/v1/authorizations" in str(c.request.url)]
    assert not gateway_calls


def test_process_pending_payment_rejects_orphan_payment_missing_order(
    http_client_settings: None,
    session: Session,
    respx_router: respx.MockRouter,
) -> None:
    payment = PaymentRecord(
        order_id=uuid4(),
        amount=Decimal("10.00"),
        currency="EUR",
        payment_method_token="pm-tok",
        status=PaymentStatus.PENDING,
    )
    with pytest.raises(PaymentHandlerInvariantError):
        process_pending_payment(session, payment)

    gateway_calls = [c for c in respx_router.calls if "/v1/authorizations" in str(c.request.url)]
    assert not gateway_calls


def test_process_pending_payment_rejects_payment_without_reservations(
    http_client_settings: None,
    session: Session,
    respx_router: respx.MockRouter,
) -> None:
    # Build a separate order+payment without any reservations.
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

    with pytest.raises(PaymentHandlerInvariantError):
        process_pending_payment(session, payment)

    gateway_calls = [c for c in respx_router.calls if "/v1/authorizations" in str(c.request.url)]
    assert not gateway_calls


def test_process_pending_payments_batch_processes_all_pending(
    http_client_settings: None,
    session: Session,
    mount_payment_success: Callable[..., None],
    add_pending_order: Callable[..., PaymentRecord],
) -> None:
    # Timestamps in the past so each PaymentRecord is older than the
    # handler's grace window (which exists to keep sales-api and the
    # handler from racing on freshly-committed PENDING rows).
    base_time = datetime.now(UTC) - timedelta(minutes=1)
    add_pending_order(created_at=base_time + timedelta(seconds=1))
    add_pending_order(created_at=base_time + timedelta(seconds=2))
    # Total now: 1 default + 2 added = 3 PENDING payments.

    mount_payment_success()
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
    http_client_settings: None,
    session: Session,
    mount_payment_success: Callable[..., None],
    add_pending_order: Callable[..., PaymentRecord],
) -> None:
    # Past timestamps so all rows are outside the handler's grace window.
    base_time = datetime.now(UTC) - timedelta(minutes=1)
    for i in range(4):
        add_pending_order(created_at=base_time + timedelta(seconds=i + 1))
    # 1 default + 4 added = 5 PENDING.

    mount_payment_success()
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


@pytest.mark.parametrize(
    "payment_record_overrides",
    [
        [
            {
                "id": _PAYMENT_ID,
                "status": "AUTHORIZED",
                "gateway_reference": "ref-already",
                "authorized_at": "2026-05-17T10:05:00+00:00",
            }
        ]
    ],
    indirect=True,
)
def test_process_pending_payments_batch_returns_empty_when_no_pending(
    http_client_settings: None,
    session: Session,
    respx_router: respx.MockRouter,
) -> None:
    results = process_pending_payments_batch(session)

    assert results == []
    gateway_calls = [c for c in respx_router.calls if "/v1/authorizations" in str(c.request.url)]
    assert not gateway_calls


def test_process_pending_payments_batch_ignores_authorized_and_failed(
    http_client_settings: None,
    session: Session,
    mount_payment_success: Callable[..., None],
    add_pending_order: Callable[..., PaymentRecord],
    default_payment: PaymentRecord,
) -> None:
    base_time = datetime.now(UTC)
    p_to_authorize = add_pending_order(created_at=base_time + timedelta(seconds=1))
    p_to_fail = add_pending_order(created_at=base_time + timedelta(seconds=2))

    p_to_authorize.authorize("ref-already")
    p_to_fail.fail("already declined")
    session.commit()

    mount_payment_success()
    results = process_pending_payments_batch(session)

    assert results == [ProcessResult.CONFIRMED]
    session.expire_all()
    db_default = default_payment
    assert db_default.status == PaymentStatus.AUTHORIZED
    # Pre-existing terminal payments unchanged.
    db_authorized = session.exec(
        select(PaymentRecord).where(PaymentRecord.id == p_to_authorize.id)
    ).one()
    assert db_authorized.status == PaymentStatus.AUTHORIZED
    db_failed = session.exec(select(PaymentRecord).where(PaymentRecord.id == p_to_fail.id)).one()
    assert db_failed.status == PaymentStatus.FAILED


def test_process_pending_payments_batch_processes_in_created_at_order(
    http_client_settings: None,
    session: Session,
    respx_router: respx.MockRouter,
    add_pending_order: Callable[..., PaymentRecord],
    default_payment: PaymentRecord,
) -> None:
    # Past timestamps so all rows are outside the handler's grace window.
    base_time = datetime.now(UTC) - timedelta(minutes=1)
    p_default = default_payment
    # Re-anchor the default order's created_at so we can predict the sort.
    db_default_order = session.exec(select(Order).where(Order.id == p_default.order_id)).one()
    db_default_order.created_at = base_time
    p_default.created_at = base_time
    session.commit()

    p_mid = add_pending_order(created_at=base_time + timedelta(seconds=10))
    p_newest = add_pending_order(created_at=base_time + timedelta(seconds=20))

    seen_idempotency_keys: list[str] = []

    def _record(request: httpx.Request) -> Response:
        seen_idempotency_keys.append(request.headers["Idempotency-Key"])
        return Response(
            200,
            json={
                "authorization_id": "auth-abc",
                "status": "authorized",
                "reference": "ref-x",
            },
        )

    respx_router.post("http://payments.test/v1/authorizations").mock(side_effect=_record)
    process_pending_payments_batch(session)

    assert seen_idempotency_keys == [str(p_default.id), str(p_mid.id), str(p_newest.id)]


def test_process_pending_payments_batch_skips_rows_inside_grace_window(
    http_client_settings: None,
    session: Session,
    mount_payment_success: Callable[..., None],
    add_pending_order: Callable[..., PaymentRecord],
    default_payment: PaymentRecord,
) -> None:
    """Rows newer than the grace window are sales-api work in flight;
    the handler must leave them alone. Without this, the handler can
    pick up a PaymentRecord that sales-api just committed PENDING and
    is about to call the gateway against, racing it for the next
    transition. The Idempotency-Key prevents double charge externally;
    this filter prevents double internal state transitions.
    """
    # Re-anchor the default payment to NOW so it sits inside the grace
    # window. Then add one more row that is also fresh.
    now = datetime.now(UTC)
    default_payment.created_at = now
    session.commit()
    add_pending_order(created_at=now)

    mount_payment_success()
    results = process_pending_payments_batch(session)

    # Both PENDING rows are inside the grace window; the handler must
    # not touch them.
    assert results == []

    session.expire_all()
    still_pending = list(
        session.exec(select(PaymentRecord).where(PaymentRecord.status == PaymentStatus.PENDING))
    )
    assert len(still_pending) == 2


def test_pending_order_from_place_order_can_be_confirmed_by_handler(
    http_client_settings: None,
    session: Session,
    mount_identity_success: Callable[..., None],
    mount_catalog_prices_success: Callable[..., None],
    mount_catalog_availability_success: Callable[..., None],
    respx_router: respx.MockRouter,
) -> None:
    """End-to-end: a PENDING order left by place_order is closed by the handler."""
    from sales.clients.payment_gateway import PaymentGatewayUnavailable

    customer_id = str(uuid4())
    product_id = str(uuid4())
    mount_identity_success(customer_id=customer_id)
    mount_catalog_prices_success(items=[(product_id, "Widget", "50.00", "EUR")])
    mount_catalog_availability_success(items=[(product_id, 10)])

    # The gateway is unavailable on the first call (place_order) and healthy
    # on the second (the handler retries). A counter-keyed side_effect lets
    # one mocked route cover both phases.
    call_count = [0]

    def _flaky(request: httpx.Request) -> Response:
        call_count[0] += 1
        if call_count[0] == 1:
            return Response(503)
        return Response(
            200,
            json={
                "authorization_id": "auth-e2e",
                "status": "authorized",
                "reference": "ref-e2e",
            },
        )

    respx_router.post("http://payments.test/v1/authorizations").mock(side_effect=_flaky)

    with pytest.raises(PaymentGatewayUnavailable):
        place_order(
            session=session,
            session_token="tok",
            items=[OrderRequestItem(product_id=product_id, quantity=2)],
            payment_method_token="pm-token-e2e",
        )

    # Reload the new payment by its distinctive token (the default base
    # payment also exists with token "pm-tok").
    session.expire_all()
    pending_payment = session.exec(
        select(PaymentRecord).where(
            PaymentRecord.payment_method_token == "pm-token-e2e",
            PaymentRecord.status == PaymentStatus.PENDING,
        )
    ).one()

    result = process_pending_payment(session, pending_payment)
    assert result == ProcessResult.CONFIRMED

    # Handler must use the same idempotency_key (payment.id).
    gateway_calls = [c for c in respx_router.calls if "/v1/authorizations" in str(c.request.url)]
    assert gateway_calls[-1].request.headers["Idempotency-Key"] == str(pending_payment.id)

    session.expire_all()
    final_payment = session.exec(
        select(PaymentRecord).where(PaymentRecord.id == pending_payment.id)
    ).one()
    assert final_payment.status == PaymentStatus.AUTHORIZED
    assert final_payment.gateway_reference == "ref-e2e"

    final_order = session.exec(select(Order).where(Order.id == pending_payment.order_id)).one()
    assert final_order.status == OrderStatus.CONFIRMED
