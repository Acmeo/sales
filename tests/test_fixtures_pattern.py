from collections.abc import Callable
from decimal import Decimal
from uuid import UUID

import pytest
from sqlalchemy.exc import IntegrityError
from sqlmodel import Session

from sales.inventory_reservation import InventoryReservation, ReservationStatus
from sales.order import Order, OrderItem, OrderStatus, load_order_by_id
from sales.outbox import OutboxEvent
from sales.payment_record import PaymentRecord, PaymentStatus

_ORDER_ID = UUID("00000000-0000-0000-0000-000000000001")
_ORDER_ITEM_ID = UUID("00000000-0000-0000-0000-000000000011")
_RESERVATION_ID = UUID("00000000-0000-0000-0000-000000000021")
_PAYMENT_ID = UUID("00000000-0000-0000-0000-000000000031")
_OUTBOX_ID = UUID("00000000-0000-0000-0000-000000000041")


# ---- default (no parametrize) ----------------------------------------------


def test_order_default_values_come_from_json(order: Order) -> None:
    assert order.id == _ORDER_ID
    assert order.status == OrderStatus.PENDING
    assert order.subtotal == Decimal("100.00")
    assert order.tax == Decimal("21.00")
    assert order.total == Decimal("121.00")


def test_order_item_default_values_come_from_json(order_item: OrderItem) -> None:
    assert order_item.id == _ORDER_ITEM_ID
    assert order_item.order_id == _ORDER_ID
    assert order_item.quantity == 2
    assert order_item.unit_price == Decimal("50.00")


def test_inventory_reservation_default_values(
    inventory_reservation: InventoryReservation,
) -> None:
    assert inventory_reservation.id == _RESERVATION_ID
    assert inventory_reservation.order_id == _ORDER_ID
    assert inventory_reservation.status == ReservationStatus.PENDING


def test_payment_record_default_values(payment_record: PaymentRecord) -> None:
    assert payment_record.id == _PAYMENT_ID
    assert payment_record.order_id == _ORDER_ID
    assert payment_record.amount == Decimal("121.00")
    assert payment_record.currency == "EUR"
    assert payment_record.status == PaymentStatus.PENDING


def test_outbox_event_default_values(outbox_event: OutboxEvent) -> None:
    assert outbox_event.id == _OUTBOX_ID
    assert outbox_event.aggregate_id == str(_ORDER_ID)
    assert outbox_event.event_type == "OrderConfirmed"
    assert outbox_event.payload == {"order_id": str(_ORDER_ID)}
    assert outbox_event.occurred_at.tzinfo is not None


# ---- single-field override -------------------------------------------------


@pytest.mark.parametrize(
    "order_overrides", [{"status": OrderStatus.CONFIRMED.value}], indirect=True
)
def test_order_override_single_field(order: Order) -> None:
    assert order.status == OrderStatus.CONFIRMED
    assert order.id == _ORDER_ID  # other fields untouched


@pytest.mark.parametrize(
    "payment_record_overrides",
    [{"status": PaymentStatus.AUTHORIZED.value, "gateway_reference": "ref-xyz"}],
    indirect=True,
)
def test_payment_record_override_multiple_fields(payment_record: PaymentRecord) -> None:
    assert payment_record.status == PaymentStatus.AUTHORIZED
    assert payment_record.gateway_reference == "ref-xyz"
    assert payment_record.amount == Decimal("121.00")  # untouched


# ---- referential identity --------------------------------------------------


def test_order_and_reservation_share_order_id(
    order: Order, inventory_reservation: InventoryReservation
) -> None:
    assert inventory_reservation.order_id == order.id


def test_order_and_order_item_share_order_id(order: Order, order_item: OrderItem) -> None:
    assert order_item.order_id == order.id


def test_order_and_payment_record_share_order_id(
    order: Order, payment_record: PaymentRecord
) -> None:
    assert payment_record.order_id == order.id


def test_order_and_outbox_event_share_aggregate_id(order: Order, outbox_event: OutboxEvent) -> None:
    assert outbox_event.aggregate_id == str(order.id)


# ---- populate_database -----------------------------------------------------


def test_populate_database_persists_single_entity(
    session: Session,
    order: Order,
    populate_database: Callable[..., None],
) -> None:
    populate_database(order)

    reloaded = load_order_by_id(session, order.id)
    assert reloaded is not None
    assert reloaded.id == order.id
    assert reloaded.total == Decimal("121.00")


def test_populate_database_parent_then_children(
    session: Session,
    order: Order,
    order_item: OrderItem,
    populate_database: Callable[..., None],
) -> None:
    populate_database(order, order_item)

    session.expire_all()
    reloaded = load_order_by_id(session, order.id)
    assert reloaded is not None
    assert len(reloaded.items) == 1
    assert reloaded.items[0].id == order_item.id


def test_populate_database_child_before_parent_violates_fk(
    order: Order,
    order_item: OrderItem,
    populate_database: Callable[..., None],
) -> None:
    with pytest.raises(IntegrityError):
        populate_database(order_item, order)


# ---- composability ---------------------------------------------------------


def test_payment_record_fixture_does_not_require_order_fixture(
    payment_record: PaymentRecord,
) -> None:
    # payment_record.order_id should come from the JSON, not from any Order
    # instance materialized elsewhere. Requesting payment_record alone proves
    # the fixtures are independent.
    assert payment_record.order_id == _ORDER_ID
