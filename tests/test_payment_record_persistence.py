from decimal import Decimal
from uuid import uuid4

from sqlmodel import Session

from sales.models.order import Order, save_order
from sales.models.payment_record import (
    PaymentRecord,
    PaymentStatus,
    load_payment_by_id,
    load_payment_for_order,
    save_payment,
)


def test_save_and_load_payment_roundtrip(session: Session) -> None:
    order = Order(
        customer_id="cust-1",
        subtotal=Decimal("10.00"),
        tax=Decimal("0.00"),
        total=Decimal("10.00"),
    )
    save_order(session, order)
    session.commit()
    assert order.id is not None

    payment = PaymentRecord(
        order_id=order.id,
        amount=Decimal("10.00"),
        currency="USD",
        payment_method_token="pm-tok",
    )
    save_payment(session, payment)
    session.commit()
    assert payment.id is not None
    payment_id = payment.id

    session.expire_all()
    loaded = load_payment_by_id(session, payment_id)
    assert loaded is not None
    assert loaded.amount == Decimal("10.00")
    assert loaded.currency == "USD"
    assert loaded.status == PaymentStatus.PENDING


def test_load_payment_by_id_returns_none_when_absent(session: Session) -> None:
    assert load_payment_by_id(session, uuid4()) is None


def test_load_payment_for_order_returns_none_when_absent(session: Session) -> None:
    order = Order(
        customer_id="cust-1",
        subtotal=Decimal("10.00"),
        tax=Decimal("0.00"),
        total=Decimal("10.00"),
    )
    save_order(session, order)
    session.commit()
    assert order.id is not None

    assert load_payment_for_order(session, order.id) is None


def test_load_payment_for_order_returns_payment_when_present(session: Session) -> None:
    order = Order(
        customer_id="cust-1",
        subtotal=Decimal("10.00"),
        tax=Decimal("0.00"),
        total=Decimal("10.00"),
    )
    save_order(session, order)
    session.commit()
    assert order.id is not None

    payment = PaymentRecord(
        order_id=order.id,
        amount=Decimal("25.00"),
        currency="EUR",
        payment_method_token="pm-tok",
    )
    save_payment(session, payment)
    session.commit()

    found = load_payment_for_order(session, order.id)
    assert found is not None
    assert found.amount == Decimal("25.00")
    assert found.currency == "EUR"
