from __future__ import annotations

from datetime import datetime
from decimal import Decimal
from uuid import UUID, uuid4

import httpx
import pytest
import respx
from httpx import Response
from sqlmodel import Session, select

from sales.clients.identity import InvalidSession
from sales.clients.payment_gateway import (
    PaymentDeclined,
    PaymentGatewayProtocolError,
    PaymentGatewayUnavailable,
)
from sales.inventory_reservation import InventoryReservation, ReservationStatus
from sales.order import Order, OrderItem, OrderStatus
from sales.outbox import OutboxEvent
from sales.payment_record import PaymentRecord, PaymentStatus
from sales.place_order import (
    CurrencyMismatch,
    InsufficientAvailability,
    OrderRequestItem,
    ProductNotInCatalog,
    place_order,
)


def _identity_response(customer_id: UUID, country_code: str = "ES") -> Response:
    return Response(
        200,
        json={
            "customer_id": str(customer_id),
            "email": "user@example.com",
            "country_code": country_code,
        },
    )


def _prices_response(items: list[tuple[UUID, str, str, str]]) -> Response:
    """items is a list of (product_id, product_name, amount, currency)."""
    return Response(
        200,
        json={
            "prices": [
                {
                    "product_id": str(pid),
                    "product_name": name,
                    "amount": amount,
                    "currency": currency,
                }
                for pid, name, amount, currency in items
            ]
        },
    )


def _availability_response(items: list[tuple[UUID, int]]) -> Response:
    return Response(
        200,
        json={"availability": [{"product_id": str(pid), "available": qty} for pid, qty in items]},
    )


def _payment_response(reference: str = "gw_ref_abc") -> Response:
    return Response(
        200,
        json={
            "authorization_id": str(uuid4()),
            "status": "authorized",
            "reference": reference,
        },
    )


def test_place_order_accepts_externally_generated_order_id(
    http_client_settings: None, session: Session
) -> None:
    customer_id = uuid4()
    product_id = uuid4()
    external_order_id = uuid4()
    with respx.mock(assert_all_called=True) as router:
        router.post("http://identity.test/v1/sessions/validate").mock(
            return_value=_identity_response(customer_id)
        )
        router.get("http://catalog.test/v1/prices").mock(
            return_value=_prices_response([(product_id, "Widget", "50.00", "EUR")])
        )
        router.get("http://catalog.test/v1/availability").mock(
            return_value=_availability_response([(product_id, 10)])
        )
        router.post("http://payments.test/v1/authorizations").mock(return_value=_payment_response())

        order = place_order(
            session=session,
            session_token="tok",
            items=[OrderRequestItem(product_id=str(product_id), quantity=1)],
            payment_method_token="pm-tok",
            order_id=external_order_id,
        )

    assert order.id == external_order_id
    db_order = session.exec(select(Order).where(Order.id == external_order_id)).one()
    assert db_order.id == external_order_id


def test_place_order_single_item_happy_path(http_client_settings: None, session: Session) -> None:
    customer_id = uuid4()
    product_id = uuid4()
    with respx.mock(assert_all_called=True) as router:
        identity_route = router.post("http://identity.test/v1/sessions/validate").mock(
            return_value=_identity_response(customer_id, country_code="ES")
        )
        prices_route = router.get("http://catalog.test/v1/prices").mock(
            return_value=_prices_response([(product_id, "Widget", "50.00", "EUR")])
        )
        availability_route = router.get("http://catalog.test/v1/availability").mock(
            return_value=_availability_response([(product_id, 10)])
        )
        gateway_route = router.post("http://payments.test/v1/authorizations").mock(
            return_value=_payment_response("gw_ref_001")
        )

        order = place_order(
            session=session,
            session_token="tok-1",
            items=[OrderRequestItem(product_id=str(product_id), quantity=2)],
            payment_method_token="pm-tok-1",
        )

    assert identity_route.called
    assert prices_route.called
    assert availability_route.called
    assert gateway_route.called

    assert order.status == OrderStatus.CONFIRMED
    assert order.customer_id == str(customer_id)
    assert order.subtotal == Decimal("100.00")
    assert order.tax == Decimal("21.00")
    assert order.total == Decimal("121.00")
    assert order.confirmed_at is not None
    assert len(order.items) == 1
    item = order.items[0]
    assert item.product_id == str(product_id)
    assert item.product_name == "Widget"
    assert item.quantity == 2
    assert item.unit_price == Decimal("50.00")

    db_orders = list(session.exec(select(Order)))
    assert len(db_orders) == 1
    db_items = list(session.exec(select(OrderItem)))
    assert len(db_items) == 1
    db_reservations = list(session.exec(select(InventoryReservation)))
    assert len(db_reservations) == 1
    assert db_reservations[0].status == ReservationStatus.CONFIRMED
    assert db_reservations[0].confirmed_at is not None
    db_payments = list(session.exec(select(PaymentRecord)))
    assert len(db_payments) == 1
    payment = db_payments[0]
    assert payment.status == PaymentStatus.AUTHORIZED
    assert payment.gateway_reference == "gw_ref_001"
    assert payment.amount == Decimal("121.00")
    assert payment.currency == "EUR"
    db_events = list(session.exec(select(OutboxEvent)))
    assert len(db_events) == 1
    assert db_events[0].event_type == "OrderConfirmed"
    assert db_events[0].aggregate_type == "Order"
    assert db_events[0].aggregate_id == str(order.id)


def test_place_order_multi_item_happy_path(http_client_settings: None, session: Session) -> None:
    customer_id = uuid4()
    p1, p2, p3 = uuid4(), uuid4(), uuid4()
    with respx.mock(assert_all_called=True) as router:
        router.post("http://identity.test/v1/sessions/validate").mock(
            return_value=_identity_response(customer_id)
        )
        router.get("http://catalog.test/v1/prices").mock(
            return_value=_prices_response(
                [
                    (p1, "Alpha", "10.00", "EUR"),
                    (p2, "Beta", "20.00", "EUR"),
                    (p3, "Gamma", "5.00", "EUR"),
                ]
            )
        )
        router.get("http://catalog.test/v1/availability").mock(
            return_value=_availability_response([(p1, 100), (p2, 100), (p3, 100)])
        )
        router.post("http://payments.test/v1/authorizations").mock(return_value=_payment_response())

        order = place_order(
            session=session,
            session_token="tok",
            items=[
                OrderRequestItem(product_id=str(p1), quantity=3),  # 30.00
                OrderRequestItem(product_id=str(p2), quantity=2),  # 40.00
                OrderRequestItem(product_id=str(p3), quantity=4),  # 20.00
            ],
            payment_method_token="pm-tok",
        )

    assert order.status == OrderStatus.CONFIRMED
    assert order.subtotal == Decimal("90.00")
    assert order.tax == Decimal("18.90")
    assert order.total == Decimal("108.90")
    assert len(order.items) == 3

    by_product = {item.product_id: item for item in order.items}
    assert by_product[str(p1)].quantity == 3
    assert by_product[str(p1)].unit_price == Decimal("10.00")
    assert by_product[str(p2)].quantity == 2
    assert by_product[str(p2)].unit_price == Decimal("20.00")
    assert by_product[str(p3)].quantity == 4
    assert by_product[str(p3)].unit_price == Decimal("5.00")

    db_reservations = list(session.exec(select(InventoryReservation)))
    assert len(db_reservations) == 3
    assert all(r.status == ReservationStatus.CONFIRMED for r in db_reservations)


def test_place_order_with_discount(http_client_settings: None, session: Session) -> None:
    customer_id = uuid4()
    product_id = uuid4()
    with respx.mock(assert_all_called=True) as router:
        router.post("http://identity.test/v1/sessions/validate").mock(
            return_value=_identity_response(customer_id)
        )
        router.get("http://catalog.test/v1/prices").mock(
            return_value=_prices_response([(product_id, "Widget", "100.00", "EUR")])
        )
        router.get("http://catalog.test/v1/availability").mock(
            return_value=_availability_response([(product_id, 10)])
        )
        router.post("http://payments.test/v1/authorizations").mock(return_value=_payment_response())

        order = place_order(
            session=session,
            session_token="tok",
            items=[OrderRequestItem(product_id=str(product_id), quantity=1)],
            payment_method_token="pm-tok",
            discount_percent=Decimal("10"),
        )

    # 100.00 - 10% = 90.00 subtotal; tax 0.21 * 90 = 18.90; total 108.90
    assert order.subtotal == Decimal("90.00")
    assert order.tax == Decimal("18.90")
    assert order.total == Decimal("108.90")


@pytest.mark.parametrize(
    "country_code,expected_tax,expected_total",
    [
        ("ES", Decimal("21.00"), Decimal("121.00")),
        ("FR", Decimal("20.00"), Decimal("120.00")),
        ("DE", Decimal("19.00"), Decimal("119.00")),
    ],
)
def test_place_order_tax_by_jurisdiction(
    http_client_settings: None,
    session: Session,
    country_code: str,
    expected_tax: Decimal,
    expected_total: Decimal,
) -> None:
    customer_id = uuid4()
    product_id = uuid4()
    with respx.mock(assert_all_called=True) as router:
        router.post("http://identity.test/v1/sessions/validate").mock(
            return_value=_identity_response(customer_id, country_code=country_code)
        )
        router.get("http://catalog.test/v1/prices").mock(
            return_value=_prices_response([(product_id, "Widget", "100.00", "EUR")])
        )
        router.get("http://catalog.test/v1/availability").mock(
            return_value=_availability_response([(product_id, 10)])
        )
        router.post("http://payments.test/v1/authorizations").mock(return_value=_payment_response())

        order = place_order(
            session=session,
            session_token="tok",
            items=[OrderRequestItem(product_id=str(product_id), quantity=1)],
            payment_method_token="pm-tok",
        )

    assert order.subtotal == Decimal("100.00")
    assert order.tax == expected_tax
    assert order.total == expected_total


def test_place_order_emits_outbox_event_with_correct_shape(
    http_client_settings: None, session: Session
) -> None:
    customer_id = uuid4()
    product_id = uuid4()
    with respx.mock(assert_all_called=True) as router:
        router.post("http://identity.test/v1/sessions/validate").mock(
            return_value=_identity_response(customer_id)
        )
        router.get("http://catalog.test/v1/prices").mock(
            return_value=_prices_response([(product_id, "Widget", "50.00", "EUR")])
        )
        router.get("http://catalog.test/v1/availability").mock(
            return_value=_availability_response([(product_id, 10)])
        )
        router.post("http://payments.test/v1/authorizations").mock(return_value=_payment_response())

        order = place_order(
            session=session,
            session_token="tok",
            items=[OrderRequestItem(product_id=str(product_id), quantity=2)],
            payment_method_token="pm-tok",
        )

    events = list(session.exec(select(OutboxEvent)))
    assert len(events) == 1
    event = events[0]
    assert event.event_type == "OrderConfirmed"
    assert event.aggregate_type == "Order"
    assert event.aggregate_id == str(order.id)

    payload = event.payload
    assert payload["order_id"] == str(order.id)
    assert payload["customer_id"] == str(customer_id)
    assert payload["total"] == "121.00"
    assert payload["currency"] == "EUR"
    assert payload["items"] == [
        {
            "product_id": str(product_id),
            "quantity": 2,
            "unit_price": "50.00",
        }
    ]
    # confirmed_at is ISO-8601 parseable to a tz-aware datetime
    parsed = datetime.fromisoformat(payload["confirmed_at"])
    assert parsed.tzinfo is not None


def test_place_order_payment_gateway_receives_idempotency_key(
    http_client_settings: None, session: Session
) -> None:
    customer_id = uuid4()
    product_id = uuid4()
    with respx.mock(assert_all_called=True) as router:
        router.post("http://identity.test/v1/sessions/validate").mock(
            return_value=_identity_response(customer_id)
        )
        router.get("http://catalog.test/v1/prices").mock(
            return_value=_prices_response([(product_id, "Widget", "50.00", "EUR")])
        )
        router.get("http://catalog.test/v1/availability").mock(
            return_value=_availability_response([(product_id, 10)])
        )
        gateway_route = router.post("http://payments.test/v1/authorizations").mock(
            return_value=_payment_response()
        )

        order = place_order(
            session=session,
            session_token="tok",
            items=[OrderRequestItem(product_id=str(product_id), quantity=1)],
            payment_method_token="pm-tok",
        )

    payment = session.exec(select(PaymentRecord).where(PaymentRecord.order_id == order.id)).one()
    request = gateway_route.calls.last.request
    assert request.headers["Idempotency-Key"] == str(payment.id)


def _assert_no_db_rows(session: Session) -> None:
    assert list(session.exec(select(Order))) == []
    assert list(session.exec(select(OrderItem))) == []
    assert list(session.exec(select(InventoryReservation))) == []
    assert list(session.exec(select(PaymentRecord))) == []
    assert list(session.exec(select(OutboxEvent))) == []


def test_place_order_product_not_in_catalog(http_client_settings: None, session: Session) -> None:
    customer_id = uuid4()
    requested = uuid4()
    other = uuid4()
    with respx.mock(assert_all_called=False) as router:
        router.post("http://identity.test/v1/sessions/validate").mock(
            return_value=_identity_response(customer_id)
        )
        router.get("http://catalog.test/v1/prices").mock(
            return_value=_prices_response([(other, "Other", "10.00", "EUR")])
        )
        router.get("http://catalog.test/v1/availability").mock(
            return_value=_availability_response([(other, 100)])
        )
        gateway_route = router.post("http://payments.test/v1/authorizations").mock(
            return_value=_payment_response()
        )

        with pytest.raises(ProductNotInCatalog):
            place_order(
                session=session,
                session_token="tok",
                items=[OrderRequestItem(product_id=str(requested), quantity=1)],
                payment_method_token="pm-tok",
            )

    assert not gateway_route.called
    _assert_no_db_rows(session)


def test_place_order_insufficient_availability(
    http_client_settings: None, session: Session
) -> None:
    customer_id = uuid4()
    product_id = uuid4()
    with respx.mock(assert_all_called=False) as router:
        router.post("http://identity.test/v1/sessions/validate").mock(
            return_value=_identity_response(customer_id)
        )
        router.get("http://catalog.test/v1/prices").mock(
            return_value=_prices_response([(product_id, "Widget", "10.00", "EUR")])
        )
        router.get("http://catalog.test/v1/availability").mock(
            return_value=_availability_response([(product_id, 1)])
        )
        gateway_route = router.post("http://payments.test/v1/authorizations").mock(
            return_value=_payment_response()
        )

        with pytest.raises(InsufficientAvailability):
            place_order(
                session=session,
                session_token="tok",
                items=[OrderRequestItem(product_id=str(product_id), quantity=5)],
                payment_method_token="pm-tok",
            )

    assert not gateway_route.called
    _assert_no_db_rows(session)


def test_place_order_empty_items(http_client_settings: None, session: Session) -> None:
    with respx.mock(assert_all_called=False) as router:
        identity_route = router.post("http://identity.test/v1/sessions/validate")
        prices_route = router.get("http://catalog.test/v1/prices")
        gateway_route = router.post("http://payments.test/v1/authorizations")

        with pytest.raises(InsufficientAvailability):
            place_order(
                session=session,
                session_token="tok",
                items=[],
                payment_method_token="pm-tok",
            )

    assert not identity_route.called
    assert not prices_route.called
    assert not gateway_route.called
    _assert_no_db_rows(session)


def test_place_order_invalid_session(http_client_settings: None, session: Session) -> None:
    product_id = uuid4()
    with respx.mock(assert_all_called=False) as router:
        router.post("http://identity.test/v1/sessions/validate").mock(
            return_value=httpx.Response(401, json={"error": "invalid_session"})
        )
        prices_route = router.get("http://catalog.test/v1/prices")
        gateway_route = router.post("http://payments.test/v1/authorizations")

        with pytest.raises(InvalidSession):
            place_order(
                session=session,
                session_token="bad-tok",
                items=[OrderRequestItem(product_id=str(product_id), quantity=1)],
                payment_method_token="pm-tok",
            )

    assert not prices_route.called
    assert not gateway_route.called
    _assert_no_db_rows(session)


def test_place_order_currency_mismatch(http_client_settings: None, session: Session) -> None:
    customer_id = uuid4()
    p1, p2 = uuid4(), uuid4()
    with respx.mock(assert_all_called=False) as router:
        router.post("http://identity.test/v1/sessions/validate").mock(
            return_value=_identity_response(customer_id)
        )
        router.get("http://catalog.test/v1/prices").mock(
            return_value=_prices_response(
                [
                    (p1, "Alpha", "10.00", "EUR"),
                    (p2, "Beta", "20.00", "USD"),
                ]
            )
        )
        router.get("http://catalog.test/v1/availability").mock(
            return_value=_availability_response([(p1, 10), (p2, 10)])
        )
        gateway_route = router.post("http://payments.test/v1/authorizations").mock(
            return_value=_payment_response()
        )

        with pytest.raises(CurrencyMismatch):
            place_order(
                session=session,
                session_token="tok",
                items=[
                    OrderRequestItem(product_id=str(p1), quantity=1),
                    OrderRequestItem(product_id=str(p2), quantity=1),
                ],
                payment_method_token="pm-tok",
            )

    assert not gateway_route.called
    _assert_no_db_rows(session)


def test_place_order_payment_declined_compensates_and_reraises(
    http_client_settings: None, session: Session
) -> None:
    customer_id = uuid4()
    product_id = uuid4()
    with respx.mock(assert_all_called=True) as router:
        router.post("http://identity.test/v1/sessions/validate").mock(
            return_value=_identity_response(customer_id)
        )
        router.get("http://catalog.test/v1/prices").mock(
            return_value=_prices_response([(product_id, "Widget", "50.00", "EUR")])
        )
        router.get("http://catalog.test/v1/availability").mock(
            return_value=_availability_response([(product_id, 10)])
        )
        router.post("http://payments.test/v1/authorizations").mock(
            return_value=Response(402, json={"status": "declined", "reason": "insufficient_funds"})
        )

        with pytest.raises(PaymentDeclined) as exc_info:
            place_order(
                session=session,
                session_token="tok",
                items=[OrderRequestItem(product_id=str(product_id), quantity=2)],
                payment_method_token="pm-tok",
            )

    assert exc_info.value.reason == "insufficient_funds"

    session.expire_all()
    db_orders = list(session.exec(select(Order)))
    assert len(db_orders) == 1
    assert db_orders[0].status == OrderStatus.CANCELLED
    assert db_orders[0].cancelled_at is not None

    db_payments = list(session.exec(select(PaymentRecord)))
    assert len(db_payments) == 1
    assert db_payments[0].status == PaymentStatus.FAILED
    assert db_payments[0].failure_reason == "insufficient_funds"
    assert db_payments[0].failed_at is not None
    assert db_payments[0].gateway_reference is None

    db_reservations = list(session.exec(select(InventoryReservation)))
    assert len(db_reservations) == 1
    assert db_reservations[0].status == ReservationStatus.RELEASED
    assert db_reservations[0].released_at is not None

    db_events = list(session.exec(select(OutboxEvent)))
    assert len(db_events) == 1
    event = db_events[0]
    assert event.event_type == "OrderCancelled"
    assert event.aggregate_type == "Order"
    assert event.aggregate_id == str(db_orders[0].id)


def test_order_cancelled_event_payload_shape(http_client_settings: None, session: Session) -> None:
    customer_id = uuid4()
    product_id = uuid4()
    with respx.mock(assert_all_called=True) as router:
        router.post("http://identity.test/v1/sessions/validate").mock(
            return_value=_identity_response(customer_id)
        )
        router.get("http://catalog.test/v1/prices").mock(
            return_value=_prices_response([(product_id, "Widget", "50.00", "EUR")])
        )
        router.get("http://catalog.test/v1/availability").mock(
            return_value=_availability_response([(product_id, 10)])
        )
        router.post("http://payments.test/v1/authorizations").mock(
            return_value=Response(402, json={"status": "declined", "reason": "do_not_honor"})
        )

        with pytest.raises(PaymentDeclined):
            place_order(
                session=session,
                session_token="tok",
                items=[OrderRequestItem(product_id=str(product_id), quantity=1)],
                payment_method_token="pm-tok",
            )

    events = list(session.exec(select(OutboxEvent)))
    assert len(events) == 1
    payload = events[0].payload
    assert UUID(payload["order_id"])  # parses as UUID
    assert payload["customer_id"] == str(customer_id)
    assert payload["reason"] == "payment_declined"
    assert payload["decline_reason"] == "do_not_honor"
    parsed = datetime.fromisoformat(payload["cancelled_at"])
    assert parsed.tzinfo is not None


def _assert_db_is_pending(session: Session) -> None:
    session.expire_all()
    db_orders = list(session.exec(select(Order)))
    assert len(db_orders) == 1
    assert db_orders[0].status == OrderStatus.PENDING
    assert db_orders[0].confirmed_at is None
    assert db_orders[0].cancelled_at is None

    db_payments = list(session.exec(select(PaymentRecord)))
    assert len(db_payments) == 1
    assert db_payments[0].status == PaymentStatus.PENDING
    assert db_payments[0].gateway_reference is None
    assert db_payments[0].failure_reason is None

    db_reservations = list(session.exec(select(InventoryReservation)))
    assert len(db_reservations) >= 1
    assert all(r.status == ReservationStatus.PENDING for r in db_reservations)

    db_events = list(session.exec(select(OutboxEvent)))
    assert db_events == []


def test_place_order_gateway_unavailable_leaves_pending_in_db(
    http_client_settings: None, session: Session
) -> None:
    customer_id = uuid4()
    product_id = uuid4()
    with respx.mock(assert_all_called=True) as router:
        router.post("http://identity.test/v1/sessions/validate").mock(
            return_value=_identity_response(customer_id)
        )
        router.get("http://catalog.test/v1/prices").mock(
            return_value=_prices_response([(product_id, "Widget", "50.00", "EUR")])
        )
        router.get("http://catalog.test/v1/availability").mock(
            return_value=_availability_response([(product_id, 10)])
        )
        router.post("http://payments.test/v1/authorizations").mock(return_value=Response(503))

        with pytest.raises(PaymentGatewayUnavailable):
            place_order(
                session=session,
                session_token="tok",
                items=[OrderRequestItem(product_id=str(product_id), quantity=2)],
                payment_method_token="pm-tok",
            )

    _assert_db_is_pending(session)


def test_place_order_gateway_timeout_leaves_pending_in_db(
    http_client_settings: None, session: Session
) -> None:
    customer_id = uuid4()
    product_id = uuid4()
    with respx.mock(assert_all_called=True) as router:
        router.post("http://identity.test/v1/sessions/validate").mock(
            return_value=_identity_response(customer_id)
        )
        router.get("http://catalog.test/v1/prices").mock(
            return_value=_prices_response([(product_id, "Widget", "50.00", "EUR")])
        )
        router.get("http://catalog.test/v1/availability").mock(
            return_value=_availability_response([(product_id, 10)])
        )
        router.post("http://payments.test/v1/authorizations").mock(
            side_effect=httpx.TimeoutException("timeout")
        )

        with pytest.raises(PaymentGatewayUnavailable):
            place_order(
                session=session,
                session_token="tok",
                items=[OrderRequestItem(product_id=str(product_id), quantity=2)],
                payment_method_token="pm-tok",
            )

    _assert_db_is_pending(session)


def test_place_order_gateway_protocol_error_leaves_pending_in_db(
    http_client_settings: None, session: Session
) -> None:
    customer_id = uuid4()
    product_id = uuid4()
    with respx.mock(assert_all_called=True) as router:
        router.post("http://identity.test/v1/sessions/validate").mock(
            return_value=_identity_response(customer_id)
        )
        router.get("http://catalog.test/v1/prices").mock(
            return_value=_prices_response([(product_id, "Widget", "50.00", "EUR")])
        )
        router.get("http://catalog.test/v1/availability").mock(
            return_value=_availability_response([(product_id, 10)])
        )
        router.post("http://payments.test/v1/authorizations").mock(
            return_value=Response(200, json={"unexpected": "shape"})
        )

        with pytest.raises(PaymentGatewayProtocolError):
            place_order(
                session=session,
                session_token="tok",
                items=[OrderRequestItem(product_id=str(product_id), quantity=2)],
                payment_method_token="pm-tok",
            )

    _assert_db_is_pending(session)
