from __future__ import annotations

import json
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

from sales.order import Order, OrderItem, OrderStatus
from sales.outbox import OutboxEvent
from sales.place_order import OrderRequestItem, place_order
from sales.shipping_dispatcher import (
    DispatchResult,
    ShippingDispatcherInvariantError,
    process_confirmed_order,
    process_pending_shipments_batch,
)

_ORDER_ID = "00000000-0000-0000-0000-000000000001"
_ORDER_ITEM_ID = "00000000-0000-0000-0000-000000000011"


# Default base: one CONFIRMED order with one item, no shipping arranged.


@pytest.fixture
def order_base() -> list[dict[str, Any]]:
    return [
        {
            "id": _ORDER_ID,
            "customer_id": "cust-1",
            "status": "CONFIRMED",
            "subtotal": "100.00",
            "tax": "21.00",
            "total": "121.00",
            "created_at": "2026-05-17T10:00:00+00:00",
            "confirmed_at": "2026-05-17T10:01:00+00:00",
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
            "quantity": 2,
            "unit_price": "50.00",
        }
    ]


@pytest.fixture
def add_confirmed_order(session: Session) -> Callable[..., Order]:
    """Append an additional CONFIRMED order with one item, no shipping arranged."""

    def _add(*, created_at: datetime | None = None) -> Order:
        when = created_at or datetime.now(UTC)
        order = Order(
            customer_id=f"cust-{uuid4()}",
            status=OrderStatus.CONFIRMED,
            subtotal=Decimal("100.00"),
            tax=Decimal("21.00"),
            total=Decimal("121.00"),
            created_at=when,
            confirmed_at=when,
        )
        order.items.append(
            OrderItem(
                order_id=order.id,
                product_id=f"prod-{uuid4()}",
                product_name="Widget",
                quantity=2,
                unit_price=Decimal("50.00"),
            )
        )
        session.add(order)
        session.commit()
        return order

    return _add


@pytest.fixture
def default_order(session: Session) -> Order:
    return session.exec(select(Order).where(Order.id == UUID(_ORDER_ID))).one()


# --- Happy path ---


def test_process_confirmed_order_with_carrier_success_arranges_shipping(
    http_client_settings: None,
    session: Session,
    mount_shipping_success: Callable[..., None],
    default_order: Order,
) -> None:
    order = default_order
    mount_shipping_success(tracking="TRK-001", reference="ref-001")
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
    http_client_settings: None,
    session: Session,
    mount_shipping_success: Callable[..., None],
    respx_router: respx.MockRouter,
    default_order: Order,
) -> None:
    order = default_order
    mount_shipping_success()
    process_confirmed_order(session, order)

    shipping_calls = [c for c in respx_router.calls if "/v1/shipments" in str(c.request.url)]
    assert shipping_calls
    request = shipping_calls[-1].request
    assert request.headers["Idempotency-Key"] == str(order.id)
    body = json.loads(request.content)
    assert body["order_id"] == str(order.id)


# --- Pending retry ---


def test_process_confirmed_order_with_carrier_unavailable_leaves_pending(
    http_client_settings: None,
    session: Session,
    mount_shipping_unavailable: Callable[[], None],
    default_order: Order,
) -> None:
    order = default_order
    mount_shipping_unavailable()
    result = process_confirmed_order(session, order)
    assert result == DispatchResult.PENDING_RETRY

    session.expire_all()
    db_order = session.exec(select(Order).where(Order.id == order.id)).one()
    assert db_order.status == OrderStatus.CONFIRMED
    assert db_order.shipping_arranged_at is None
    assert db_order.shipping_tracking_number is None
    assert list(session.exec(select(OutboxEvent))) == []


def test_process_confirmed_order_with_carrier_timeout_leaves_pending(
    http_client_settings: None,
    session: Session,
    respx_router: respx.MockRouter,
    default_order: Order,
) -> None:
    order = default_order
    respx_router.post("http://shipping.test/v1/shipments").mock(
        side_effect=httpx.TimeoutException("timeout")
    )
    result = process_confirmed_order(session, order)
    assert result == DispatchResult.PENDING_RETRY

    session.expire_all()
    db_order = session.exec(select(Order).where(Order.id == order.id)).one()
    assert db_order.shipping_arranged_at is None
    assert list(session.exec(select(OutboxEvent))) == []


def test_process_confirmed_order_with_carrier_protocol_error_leaves_pending(
    http_client_settings: None,
    session: Session,
    respx_router: respx.MockRouter,
    default_order: Order,
) -> None:
    order = default_order
    respx_router.post("http://shipping.test/v1/shipments").mock(
        return_value=Response(200, json={"unexpected": "shape"})
    )
    result = process_confirmed_order(session, order)
    assert result == DispatchResult.PENDING_RETRY

    session.expire_all()
    db_order = session.exec(select(Order).where(Order.id == order.id)).one()
    assert db_order.shipping_arranged_at is None
    assert list(session.exec(select(OutboxEvent))) == []


# --- Preconditions ---


@pytest.mark.parametrize(
    "order_overrides",
    [
        [
            {
                "id": _ORDER_ID,
                "status": "PENDING",
                "confirmed_at": None,
            }
        ]
    ],
    indirect=True,
)
def test_process_confirmed_order_rejects_pending_order(
    http_client_settings: None,
    session: Session,
    respx_router: respx.MockRouter,
    default_order: Order,
) -> None:
    order = default_order
    with pytest.raises(ShippingDispatcherInvariantError):
        process_confirmed_order(session, order)
    shipping_calls = [c for c in respx_router.calls if "/v1/shipments" in str(c.request.url)]
    assert not shipping_calls


@pytest.mark.parametrize(
    "order_overrides",
    [
        [
            {
                "id": _ORDER_ID,
                "status": "CANCELLED",
                "cancelled_at": "2026-05-17T10:02:00+00:00",
            }
        ]
    ],
    indirect=True,
)
def test_process_confirmed_order_rejects_cancelled_order(
    http_client_settings: None,
    session: Session,
    respx_router: respx.MockRouter,
    default_order: Order,
) -> None:
    order = default_order
    with pytest.raises(ShippingDispatcherInvariantError):
        process_confirmed_order(session, order)
    shipping_calls = [c for c in respx_router.calls if "/v1/shipments" in str(c.request.url)]
    assert not shipping_calls


@pytest.mark.parametrize(
    "order_overrides",
    [
        [
            {
                "id": _ORDER_ID,
                "shipping_tracking_number": "TRK-PREV",
                "shipping_arranged_at": "2026-05-17T10:03:00+00:00",
            }
        ]
    ],
    indirect=True,
)
def test_process_confirmed_order_rejects_already_arranged(
    http_client_settings: None,
    session: Session,
    respx_router: respx.MockRouter,
    default_order: Order,
) -> None:
    order = default_order
    with pytest.raises(ShippingDispatcherInvariantError):
        process_confirmed_order(session, order)
    shipping_calls = [c for c in respx_router.calls if "/v1/shipments" in str(c.request.url)]
    assert not shipping_calls


# --- Batch ---


def test_process_pending_shipments_batch_processes_all_eligible(
    http_client_settings: None,
    session: Session,
    mount_shipping_success: Callable[..., None],
    add_confirmed_order: Callable[..., Order],
) -> None:
    base = datetime.now(UTC)
    add_confirmed_order(created_at=base + timedelta(seconds=1))
    add_confirmed_order(created_at=base + timedelta(seconds=2))
    # 1 default + 2 added = 3 eligible.

    mount_shipping_success()
    results = process_pending_shipments_batch(session)

    assert results == [DispatchResult.SHIPPED, DispatchResult.SHIPPED, DispatchResult.SHIPPED]
    session.expire_all()
    arranged = list(
        session.exec(select(Order).where(Order.shipping_arranged_at.is_not(None)))  # type: ignore[union-attr]
    )
    assert len(arranged) == 3


def test_process_pending_shipments_batch_respects_batch_size(
    http_client_settings: None,
    session: Session,
    mount_shipping_success: Callable[..., None],
    add_confirmed_order: Callable[..., Order],
) -> None:
    base = datetime.now(UTC)
    for i in range(4):
        add_confirmed_order(created_at=base + timedelta(seconds=i + 1))
    # 1 default + 4 added = 5 eligible.

    mount_shipping_success()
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


@pytest.mark.parametrize(
    "order_overrides",
    [
        [
            {
                "id": _ORDER_ID,
                "status": "PENDING",
                "confirmed_at": None,
            }
        ]
    ],
    indirect=True,
)
def test_process_pending_shipments_batch_returns_empty_when_no_eligible(
    http_client_settings: None,
    session: Session,
    respx_router: respx.MockRouter,
) -> None:
    results = process_pending_shipments_batch(session)
    assert results == []
    shipping_calls = [c for c in respx_router.calls if "/v1/shipments" in str(c.request.url)]
    assert not shipping_calls


def test_process_pending_shipments_batch_ignores_pending_and_cancelled_orders(
    http_client_settings: None,
    session: Session,
    mount_shipping_success: Callable[..., None],
    add_confirmed_order: Callable[..., Order],
    default_order: Order,
) -> None:
    base = datetime.now(UTC)
    confirmed = default_order
    # Anchor default order's created_at for predictable test layout.
    confirmed.created_at = base
    session.commit()

    pending_order = Order(
        customer_id="c",
        status=OrderStatus.PENDING,
        subtotal=Decimal("10.00"),
        tax=Decimal("0.00"),
        total=Decimal("10.00"),
        created_at=base + timedelta(seconds=1),
    )
    session.add(pending_order)

    to_cancel = add_confirmed_order(created_at=base + timedelta(seconds=2))
    to_cancel.cancel()
    session.commit()

    mount_shipping_success()
    results = process_pending_shipments_batch(session)

    assert results == [DispatchResult.SHIPPED]
    session.expire_all()
    db_confirmed = session.exec(select(Order).where(Order.id == confirmed.id)).one()
    assert db_confirmed.shipping_arranged_at is not None
    db_cancelled = session.exec(select(Order).where(Order.id == to_cancel.id)).one()
    assert db_cancelled.shipping_arranged_at is None


def test_process_pending_shipments_batch_ignores_already_arranged_orders(
    http_client_settings: None,
    session: Session,
    mount_shipping_success: Callable[..., None],
    add_confirmed_order: Callable[..., Order],
    default_order: Order,
) -> None:
    base = datetime.now(UTC)
    already = default_order
    already.created_at = base
    already.arrange_shipping("TRK-OLD")
    session.commit()

    pending_one = add_confirmed_order(created_at=base + timedelta(seconds=1))

    mount_shipping_success(tracking="TRK-NEW")
    results = process_pending_shipments_batch(session)

    assert results == [DispatchResult.SHIPPED]
    session.expire_all()
    db_already = session.exec(select(Order).where(Order.id == already.id)).one()
    assert db_already.shipping_tracking_number == "TRK-OLD"
    db_new = session.exec(select(Order).where(Order.id == pending_one.id)).one()
    assert db_new.shipping_tracking_number == "TRK-NEW"


def test_process_pending_shipments_batch_processes_in_created_at_order(
    http_client_settings: None,
    session: Session,
    respx_router: respx.MockRouter,
    add_confirmed_order: Callable[..., Order],
    default_order: Order,
) -> None:
    base = datetime.now(UTC)
    oldest = default_order
    oldest.created_at = base
    session.commit()
    mid = add_confirmed_order(created_at=base + timedelta(seconds=10))
    newest = add_confirmed_order(created_at=base + timedelta(seconds=20))

    seen_keys: list[str] = []

    def _record(request: httpx.Request) -> Response:
        seen_keys.append(request.headers["Idempotency-Key"])
        return Response(
            200,
            json={
                "tracking_number": "TRK-X",
                "carrier_reference": "carrier-ref-x",
                "estimated_delivery_at": "2026-05-25T10:00:00+00:00",
            },
        )

    respx_router.post("http://shipping.test/v1/shipments").mock(side_effect=_record)
    process_pending_shipments_batch(session)

    assert seen_keys == [str(oldest.id), str(mid.id), str(newest.id)]


# --- End-to-end ---


def test_full_lifecycle_from_place_order_to_shipped(
    http_client_settings: None,
    session: Session,
    mount_identity_success: Callable[..., None],
    mount_catalog_prices_success: Callable[..., None],
    mount_catalog_availability_success: Callable[..., None],
    mount_payment_success: Callable[..., None],
    mount_shipping_success: Callable[..., None],
) -> None:
    """place_order (happy path) -> dispatcher -> order is shipped."""
    customer_id = str(uuid4())
    product_id = str(uuid4())
    mount_identity_success(customer_id=customer_id)
    mount_catalog_prices_success(items=[(product_id, "Widget", "50.00", "EUR")])
    mount_catalog_availability_success(items=[(product_id, 10)])
    mount_payment_success(reference="ref-e2e")
    mount_shipping_success(tracking="TRK-LIFECYCLE", reference="ref-lifecycle")

    order = place_order(
        session=session,
        session_token="tok",
        items=[OrderRequestItem(product_id=product_id, quantity=2)],
        payment_method_token="pm-tok",
    )

    assert order.status == OrderStatus.CONFIRMED
    result = process_confirmed_order(session, order)
    assert result == DispatchResult.SHIPPED

    session.expire_all()
    db_order = session.exec(select(Order).where(Order.id == order.id)).one()
    assert db_order.status == OrderStatus.CONFIRMED
    assert db_order.shipping_arranged_at is not None
    assert db_order.shipping_tracking_number == "TRK-LIFECYCLE"

    # Outbox has both OrderConfirmed (from place_order) and ShippingArranged.
    events = list(
        session.exec(select(OutboxEvent).where(OutboxEvent.aggregate_id == str(order.id)))
    )
    event_types = [e.event_type for e in events]
    assert "OrderConfirmed" in event_types
    assert "ShippingArranged" in event_types
