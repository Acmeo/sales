from datetime import UTC, datetime, timedelta
from decimal import Decimal
from uuid import UUID, uuid4

from sqlmodel import Session

from sales.inventory_reservation import (
    InventoryReservation,
    load_reservation_by_id,
    load_reservations_for_order,
    save_reservation,
)
from sales.order import Order, save_order


def _make_order(customer_id: str = "cust-1") -> Order:
    return Order(
        customer_id=customer_id,
        subtotal=Decimal("10.00"),
        tax=Decimal("0.00"),
        total=Decimal("10.00"),
    )


def _make_reservation(order_id: UUID, product_id: str = "p1") -> InventoryReservation:
    return InventoryReservation(
        order_id=order_id,
        product_id=product_id,
        quantity=1,
        expires_at=datetime.now(UTC) + timedelta(minutes=10),
    )


def test_save_and_load_reservation_roundtrip(session: Session) -> None:
    order = _make_order()
    save_order(session, order)
    session.commit()
    assert order.id is not None

    reservation = _make_reservation(order.id, "p1")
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
    order_a = _make_order("cust-a")
    order_b = _make_order("cust-b")
    save_order(session, order_a)
    save_order(session, order_b)
    session.commit()
    assert order_a.id is not None
    assert order_b.id is not None

    save_reservation(session, _make_reservation(order_a.id, "p1"))
    save_reservation(session, _make_reservation(order_a.id, "p2"))
    save_reservation(session, _make_reservation(order_b.id, "p3"))
    session.commit()

    for_a = load_reservations_for_order(session, order_a.id)
    for_b = load_reservations_for_order(session, order_b.id)

    assert {r.product_id for r in for_a} == {"p1", "p2"}
    assert {r.product_id for r in for_b} == {"p3"}
