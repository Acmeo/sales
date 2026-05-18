from datetime import UTC, datetime, timedelta
from decimal import Decimal
from uuid import uuid4

from sqlmodel import Session

from sales.models.inventory_reservation import (
    InventoryReservation,
    load_reservation_by_id,
    load_reservations_for_order,
    save_reservation,
)
from sales.models.order import Order, save_order


def test_save_and_load_reservation_roundtrip(session: Session) -> None:
    order = Order(
        customer_id="cust-1",
        subtotal=Decimal("10.00"),
        tax=Decimal("0.00"),
        total=Decimal("10.00"),
    )
    save_order(session, order)
    session.commit()
    assert order.id is not None

    reservation = InventoryReservation(
        order_id=order.id,
        product_id="p1",
        quantity=1,
        expires_at=datetime.now(UTC) + timedelta(minutes=10),
    )
    save_reservation(session, reservation)
    session.commit()
    assert reservation.id is not None
    reservation_id = reservation.id

    session.expire_all()
    loaded = load_reservation_by_id(session, reservation_id)
    assert loaded is not None
    assert loaded.product_id == "p1"
    assert loaded.order_id == order.id


def test_load_reservation_by_id_returns_none_when_absent(session: Session) -> None:
    assert load_reservation_by_id(session, uuid4()) is None


def test_load_reservations_for_order_filters_by_order(session: Session) -> None:
    order_a = Order(
        customer_id="cust-a",
        subtotal=Decimal("10.00"),
        tax=Decimal("0.00"),
        total=Decimal("10.00"),
    )
    order_b = Order(
        customer_id="cust-b",
        subtotal=Decimal("10.00"),
        tax=Decimal("0.00"),
        total=Decimal("10.00"),
    )
    save_order(session, order_a)
    save_order(session, order_b)
    session.commit()
    assert order_a.id is not None
    assert order_b.id is not None

    expires = datetime.now(UTC) + timedelta(minutes=10)
    save_reservation(
        session,
        InventoryReservation(order_id=order_a.id, product_id="p1", quantity=1, expires_at=expires),
    )
    save_reservation(
        session,
        InventoryReservation(order_id=order_a.id, product_id="p2", quantity=1, expires_at=expires),
    )
    save_reservation(
        session,
        InventoryReservation(order_id=order_b.id, product_id="p3", quantity=1, expires_at=expires),
    )
    session.commit()

    for_a = load_reservations_for_order(session, order_a.id)
    for_b = load_reservations_for_order(session, order_b.id)

    assert {r.product_id for r in for_a} == {"p1", "p2"}
    assert {r.product_id for r in for_b} == {"p3"}
