from datetime import UTC, datetime
from decimal import Decimal
from uuid import uuid4

import pytest

from sales.models.order import Order, OrderInvariantError, OrderItem, OrderStateError, OrderStatus


def test_order_is_pending_and_timestamped_on_creation() -> None:
    before = datetime.now(UTC)
    order = Order(
        customer_id="cust-1",
        subtotal=Decimal("10.00"),
        tax=Decimal("1.00"),
        total=Decimal("11.00"),
    )
    after = datetime.now(UTC)

    assert order.status == OrderStatus.PENDING
    assert order.confirmed_at is None
    assert order.cancelled_at is None
    assert before <= order.created_at <= after


def test_order_rejects_empty_customer_id() -> None:
    with pytest.raises(OrderInvariantError):
        Order(
            customer_id="   ",
            subtotal=Decimal("10.00"),
            tax=Decimal("1.00"),
            total=Decimal("11.00"),
        )


def test_order_rejects_negative_subtotal() -> None:
    with pytest.raises(OrderInvariantError):
        Order(
            customer_id="cust-1",
            subtotal=Decimal("-0.01"),
            tax=Decimal("1.00"),
            total=Decimal("11.00"),
        )


def test_order_rejects_negative_tax() -> None:
    with pytest.raises(OrderInvariantError):
        Order(
            customer_id="cust-1",
            subtotal=Decimal("10.00"),
            tax=Decimal("-0.01"),
            total=Decimal("11.00"),
        )


def test_order_rejects_negative_total() -> None:
    with pytest.raises(OrderInvariantError):
        Order(
            customer_id="cust-1",
            subtotal=Decimal("10.00"),
            tax=Decimal("1.00"),
            total=Decimal("-0.01"),
        )


def test_order_item_rejects_zero_quantity() -> None:
    with pytest.raises(OrderInvariantError):
        OrderItem(
            order_id=uuid4(),
            product_id="sku-1",
            product_name="Widget",
            quantity=0,
            unit_price=Decimal("5.00"),
        )


def test_order_item_rejects_negative_quantity() -> None:
    with pytest.raises(OrderInvariantError):
        OrderItem(
            order_id=uuid4(),
            product_id="sku-1",
            product_name="Widget",
            quantity=-1,
            unit_price=Decimal("5.00"),
        )


def test_order_item_rejects_zero_unit_price() -> None:
    with pytest.raises(OrderInvariantError):
        OrderItem(
            order_id=uuid4(),
            product_id="sku-1",
            product_name="Widget",
            quantity=2,
            unit_price=Decimal("0"),
        )


def test_order_item_rejects_negative_unit_price() -> None:
    with pytest.raises(OrderInvariantError):
        OrderItem(
            order_id=uuid4(),
            product_id="sku-1",
            product_name="Widget",
            quantity=2,
            unit_price=Decimal("-1.00"),
        )


def test_order_item_rejects_empty_product_id() -> None:
    with pytest.raises(OrderInvariantError):
        OrderItem(
            order_id=uuid4(),
            product_id="   ",
            product_name="Widget",
            quantity=2,
            unit_price=Decimal("5.00"),
        )


def test_order_item_rejects_empty_product_name() -> None:
    with pytest.raises(OrderInvariantError):
        OrderItem(
            order_id=uuid4(),
            product_id="sku-1",
            product_name="   ",
            quantity=2,
            unit_price=Decimal("5.00"),
        )


def test_order_item_line_total_single_unit() -> None:
    item = OrderItem(
        order_id=uuid4(),
        product_id="sku-1",
        product_name="Widget",
        quantity=1,
        unit_price=Decimal("5.00"),
    )
    assert item.line_total == Decimal("5.00")


def test_order_item_line_total_multiple_units() -> None:
    item = OrderItem(
        order_id=uuid4(),
        product_id="sku-1",
        product_name="Widget",
        quantity=3,
        unit_price=Decimal("2.50"),
    )
    assert item.line_total == Decimal("7.50")


def test_order_item_line_total_fractional_price() -> None:
    item = OrderItem(
        order_id=uuid4(),
        product_id="sku-1",
        product_name="Widget",
        quantity=10,
        unit_price=Decimal("0.99"),
    )
    assert item.line_total == Decimal("9.90")


def test_confirm_pending_order_sets_status_and_timestamp() -> None:
    order = Order(
        customer_id="cust-1",
        subtotal=Decimal("10.00"),
        tax=Decimal("1.00"),
        total=Decimal("11.00"),
    )
    before = datetime.now(UTC)
    order.confirm()
    after = datetime.now(UTC)

    assert order.status == OrderStatus.CONFIRMED
    assert order.confirmed_at is not None
    assert before <= order.confirmed_at <= after


def test_confirm_already_confirmed_order_raises() -> None:
    order = Order(
        customer_id="cust-1",
        subtotal=Decimal("10.00"),
        tax=Decimal("1.00"),
        total=Decimal("11.00"),
    )
    order.confirm()
    with pytest.raises(OrderStateError):
        order.confirm()


def test_confirm_cancelled_order_raises() -> None:
    order = Order(
        customer_id="cust-1",
        subtotal=Decimal("10.00"),
        tax=Decimal("1.00"),
        total=Decimal("11.00"),
    )
    order.cancel()
    with pytest.raises(OrderStateError):
        order.confirm()


def test_cancel_pending_order_sets_status_and_timestamp() -> None:
    order = Order(
        customer_id="cust-1",
        subtotal=Decimal("10.00"),
        tax=Decimal("1.00"),
        total=Decimal("11.00"),
    )
    before = datetime.now(UTC)
    order.cancel()
    after = datetime.now(UTC)

    assert order.status == OrderStatus.CANCELLED
    assert order.cancelled_at is not None
    assert before <= order.cancelled_at <= after


def test_cancel_confirmed_order_transitions_to_cancelled() -> None:
    order = Order(
        customer_id="cust-1",
        subtotal=Decimal("10.00"),
        tax=Decimal("1.00"),
        total=Decimal("11.00"),
    )
    order.confirm()
    order.cancel()

    assert order.status == OrderStatus.CANCELLED
    assert order.cancelled_at is not None


def test_cancel_already_cancelled_order_raises() -> None:
    order = Order(
        customer_id="cust-1",
        subtotal=Decimal("10.00"),
        tax=Decimal("1.00"),
        total=Decimal("11.00"),
    )
    order.cancel()
    with pytest.raises(OrderStateError):
        order.cancel()


def test_arrange_shipping_on_confirmed_order_sets_fields() -> None:
    order = Order(
        customer_id="cust-1",
        subtotal=Decimal("10.00"),
        tax=Decimal("1.00"),
        total=Decimal("11.00"),
    )
    order.confirm()
    before = datetime.now(UTC)
    order.arrange_shipping("TRK-123")
    after = datetime.now(UTC)

    assert order.shipping_tracking_number == "TRK-123"
    assert order.shipping_arranged_at is not None
    assert before <= order.shipping_arranged_at <= after
    # Status stays CONFIRMED.
    assert order.status == OrderStatus.CONFIRMED


def test_arrange_shipping_on_pending_order_raises() -> None:
    order = Order(
        customer_id="cust-1",
        subtotal=Decimal("10.00"),
        tax=Decimal("1.00"),
        total=Decimal("11.00"),
    )
    with pytest.raises(OrderStateError):
        order.arrange_shipping("TRK-123")


def test_arrange_shipping_on_cancelled_order_raises() -> None:
    order = Order(
        customer_id="cust-1",
        subtotal=Decimal("10.00"),
        tax=Decimal("1.00"),
        total=Decimal("11.00"),
    )
    order.cancel()
    with pytest.raises(OrderStateError):
        order.arrange_shipping("TRK-123")


def test_arrange_shipping_twice_raises() -> None:
    order = Order(
        customer_id="cust-1",
        subtotal=Decimal("10.00"),
        tax=Decimal("1.00"),
        total=Decimal("11.00"),
    )
    order.confirm()
    order.arrange_shipping("TRK-1")
    with pytest.raises(OrderStateError):
        order.arrange_shipping("TRK-2")


def test_arrange_shipping_with_empty_tracking_number_raises() -> None:
    order = Order(
        customer_id="cust-1",
        subtotal=Decimal("10.00"),
        tax=Decimal("1.00"),
        total=Decimal("11.00"),
    )
    order.confirm()
    with pytest.raises(OrderInvariantError):
        order.arrange_shipping("   ")
