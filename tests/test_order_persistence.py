from decimal import Decimal
from uuid import UUID, uuid4

from sqlmodel import Session

from sales.order import (
    Order,
    OrderItem,
    OrderStatus,
    load_order_by_id,
    save_order,
)


def _make_order(customer_id: str = "cust-1") -> Order:
    return Order(
        customer_id=customer_id,
        subtotal=Decimal("10.00"),
        tax=Decimal("2.10"),
        total=Decimal("12.10"),
    )


def _make_item(product_id: str = "p1", quantity: int = 1) -> OrderItem:
    return OrderItem(
        product_id=product_id,
        product_name=f"Name {product_id}",
        quantity=quantity,
        unit_price=Decimal("5.00"),
    )


def test_save_order_assigns_id(session: Session) -> None:
    order = _make_order()
    # UUID is generated in memory by default_factory at construction time.
    assert isinstance(order.id, UUID)
    constructed_id = order.id

    save_order(session, order)
    session.commit()

    assert order.id == constructed_id


def test_save_order_cascades_items(session: Session) -> None:
    order = _make_order()
    order.items = [_make_item("p1", 2), _make_item("p2", 3)]
    save_order(session, order)
    session.commit()
    order_id = order.id
    assert order_id is not None
    session.expire_all()

    reloaded = load_order_by_id(session, order_id)
    assert reloaded is not None
    assert {item.product_id for item in reloaded.items} == {"p1", "p2"}
    assert sum(item.quantity for item in reloaded.items) == 5


def test_save_order_applies_changes_to_existing_row(session: Session) -> None:
    order = _make_order()
    save_order(session, order)
    session.commit()
    order_id = order.id
    assert order_id is not None

    order.confirm()
    save_order(session, order)
    session.commit()
    session.expire_all()

    reloaded = load_order_by_id(session, order_id)
    assert reloaded is not None
    assert reloaded.status == OrderStatus.CONFIRMED
    assert reloaded.confirmed_at is not None


def test_load_order_by_id_returns_none_when_absent(session: Session) -> None:
    assert load_order_by_id(session, uuid4()) is None


def test_load_order_by_id_eager_loads_items(session: Session) -> None:
    order = _make_order()
    order.items = [_make_item("p1", 1), _make_item("p2", 2)]
    save_order(session, order)
    session.commit()
    order_id = order.id
    assert order_id is not None

    session.expire_all()
    reloaded = load_order_by_id(session, order_id)
    assert reloaded is not None

    # After expire_all, attribute access on a non-eager relationship would
    # trigger a fresh query. With selectinload the items must already be
    # populated on the loaded instance without further lazy loading.
    session.close()
    assert len(reloaded.items) == 2
    assert {item.product_id for item in reloaded.items} == {"p1", "p2"}
