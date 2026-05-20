from decimal import Decimal

import pytest

from sales.pricing import (
    CartItemInput,
    PricedItem,
    PricingInputError,
    PricingResult,
    apply_pricing,
)


def test_single_item_no_discount() -> None:
    items = [
        CartItemInput(
            product_id="p1",
            product_name="Widget",
            quantity=2,
            unit_price=Decimal("5.00"),
        ),
    ]

    result = apply_pricing(items)

    assert result.items[0].line_total == Decimal("10.00")
    assert result.subtotal_before_discount == Decimal("10.00")
    assert result.discount_amount == Decimal("0.00")
    assert result.subtotal == Decimal("10.00")


def test_multiple_items_no_discount() -> None:
    items = [
        CartItemInput(
            product_id="p1", product_name="Widget", quantity=2, unit_price=Decimal("5.00")
        ),
        CartItemInput(
            product_id="p2", product_name="Gadget", quantity=3, unit_price=Decimal("4.50")
        ),
    ]

    result = apply_pricing(items)

    assert result.items[0].line_total == Decimal("10.00")
    assert result.items[1].line_total == Decimal("13.50")
    assert result.subtotal_before_discount == Decimal("23.50")
    assert result.discount_amount == Decimal("0.00")
    assert result.subtotal == Decimal("23.50")


def test_single_item_with_ten_percent_discount() -> None:
    items = [
        CartItemInput(
            product_id="p1",
            product_name="Widget",
            quantity=2,
            unit_price=Decimal("5.00"),
        ),
    ]

    result = apply_pricing(items, discount_percent=Decimal("10"))

    assert result.subtotal_before_discount == Decimal("10.00")
    assert result.discount_amount == Decimal("1.00")
    assert result.subtotal == Decimal("9.00")


def test_zero_percent_discount_behaves_like_no_discount() -> None:
    items = [
        CartItemInput(
            product_id="p1",
            product_name="Widget",
            quantity=1,
            unit_price=Decimal("7.50"),
        ),
    ]

    result = apply_pricing(items, discount_percent=Decimal("0"))

    assert result.discount_amount == Decimal("0.00")
    assert result.subtotal == Decimal("7.50")
    assert result.subtotal == result.subtotal_before_discount


def test_one_hundred_percent_discount_zeroes_subtotal() -> None:
    items = [
        CartItemInput(
            product_id="p1",
            product_name="Widget",
            quantity=2,
            unit_price=Decimal("5.00"),
        ),
    ]

    result = apply_pricing(items, discount_percent=Decimal("100"))

    assert result.discount_amount == Decimal("10.00")
    assert result.subtotal == Decimal("0.00")


def test_rounding_half_up_on_line_total() -> None:
    items = [
        CartItemInput(
            product_id="p1",
            product_name="Widget",
            quantity=3,
            unit_price=Decimal("3.333"),
        ),
    ]

    result = apply_pricing(items)

    # 3.333 * 3 = 9.999, rounds HALF_UP to 10.00
    assert result.items[0].line_total == Decimal("10.00")
    assert result.subtotal_before_discount == Decimal("10.00")
    assert result.subtotal == Decimal("10.00")


def test_empty_cart_raises() -> None:
    with pytest.raises(PricingInputError):
        apply_pricing([])


def test_empty_product_id_raises() -> None:
    items = [
        CartItemInput(
            product_id="",
            product_name="Widget",
            quantity=1,
            unit_price=Decimal("5.00"),
        ),
    ]
    with pytest.raises(PricingInputError):
        apply_pricing(items)


def test_whitespace_product_id_raises() -> None:
    items = [
        CartItemInput(
            product_id="   ",
            product_name="Widget",
            quantity=1,
            unit_price=Decimal("5.00"),
        ),
    ]
    with pytest.raises(PricingInputError):
        apply_pricing(items)


def test_empty_product_name_raises() -> None:
    items = [
        CartItemInput(
            product_id="p1",
            product_name="",
            quantity=1,
            unit_price=Decimal("5.00"),
        ),
    ]
    with pytest.raises(PricingInputError):
        apply_pricing(items)


def test_zero_quantity_raises() -> None:
    items = [
        CartItemInput(
            product_id="p1",
            product_name="Widget",
            quantity=0,
            unit_price=Decimal("5.00"),
        ),
    ]
    with pytest.raises(PricingInputError):
        apply_pricing(items)


def test_negative_quantity_raises() -> None:
    items = [
        CartItemInput(
            product_id="p1",
            product_name="Widget",
            quantity=-1,
            unit_price=Decimal("5.00"),
        ),
    ]
    with pytest.raises(PricingInputError):
        apply_pricing(items)


def test_zero_unit_price_raises() -> None:
    items = [
        CartItemInput(
            product_id="p1",
            product_name="Widget",
            quantity=1,
            unit_price=Decimal("0"),
        ),
    ]
    with pytest.raises(PricingInputError):
        apply_pricing(items)


def test_negative_unit_price_raises() -> None:
    items = [
        CartItemInput(
            product_id="p1",
            product_name="Widget",
            quantity=1,
            unit_price=Decimal("-1.00"),
        ),
    ]
    with pytest.raises(PricingInputError):
        apply_pricing(items)


def test_negative_discount_percent_raises() -> None:
    items = [
        CartItemInput(
            product_id="p1",
            product_name="Widget",
            quantity=1,
            unit_price=Decimal("5.00"),
        ),
    ]
    with pytest.raises(PricingInputError):
        apply_pricing(items, discount_percent=Decimal("-1"))


def test_discount_percent_above_one_hundred_raises() -> None:
    items = [
        CartItemInput(
            product_id="p1",
            product_name="Widget",
            quantity=1,
            unit_price=Decimal("5.00"),
        ),
    ]
    with pytest.raises(PricingInputError):
        apply_pricing(items, discount_percent=Decimal("101"))


def test_result_types_and_decimal_places() -> None:
    items = [
        CartItemInput(
            product_id="p1", product_name="Widget", quantity=2, unit_price=Decimal("5.00")
        ),
        CartItemInput(
            product_id="p2", product_name="Gadget", quantity=1, unit_price=Decimal("3.00")
        ),
    ]

    result = apply_pricing(items, discount_percent=Decimal("10"))

    assert isinstance(result, PricingResult)
    assert isinstance(result.items, tuple)
    assert all(isinstance(item, PricedItem) for item in result.items)
    for priced in result.items:
        assert isinstance(priced.line_total, Decimal)
        assert priced.line_total.as_tuple().exponent == -2
    assert isinstance(result.subtotal_before_discount, Decimal)
    assert isinstance(result.discount_amount, Decimal)
    assert isinstance(result.subtotal, Decimal)
    assert result.subtotal_before_discount.as_tuple().exponent == -2
    assert result.discount_amount.as_tuple().exponent == -2
    assert result.subtotal.as_tuple().exponent == -2
