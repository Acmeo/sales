from decimal import Decimal

import pytest

from sales.tax import TaxBreakdown, TaxInputError, compute_tax


def test_spain_standard_vat() -> None:
    breakdown = compute_tax(Decimal("100.00"), "ES")

    assert breakdown.jurisdiction == "ES"
    assert breakdown.rate == Decimal("0.21")
    assert breakdown.taxable_amount == Decimal("100.00")
    assert breakdown.tax == Decimal("21.00")
    assert breakdown.total == Decimal("121.00")


def test_france_standard_vat() -> None:
    breakdown = compute_tax(Decimal("50.00"), "FR")

    assert breakdown.rate == Decimal("0.20")
    assert breakdown.tax == Decimal("10.00")
    assert breakdown.total == Decimal("60.00")


def test_california_sales_tax() -> None:
    breakdown = compute_tax(Decimal("100.00"), "US-CA")

    assert breakdown.rate == Decimal("0.0725")
    assert breakdown.tax == Decimal("7.25")
    assert breakdown.total == Decimal("107.25")


def test_new_york_rounding_half_up() -> None:
    # 10.00 * 0.08875 = 0.8875, ROUND_HALF_UP -> 0.89
    breakdown = compute_tax(Decimal("10.00"), "US-NY")

    assert breakdown.tax == Decimal("0.89")
    assert breakdown.total == Decimal("10.89")


def test_zero_taxable_amount() -> None:
    breakdown = compute_tax(Decimal("0.00"), "ES")

    assert breakdown.taxable_amount == Decimal("0.00")
    assert breakdown.tax == Decimal("0.00")
    assert breakdown.total == Decimal("0.00")


def test_negative_taxable_amount_raises() -> None:
    with pytest.raises(TaxInputError):
        compute_tax(Decimal("-0.01"), "ES")


def test_empty_jurisdiction_raises() -> None:
    with pytest.raises(TaxInputError):
        compute_tax(Decimal("100.00"), "")


def test_whitespace_jurisdiction_raises() -> None:
    with pytest.raises(TaxInputError):
        compute_tax(Decimal("100.00"), "   ")


def test_unknown_jurisdiction_raises_with_code_in_message() -> None:
    with pytest.raises(TaxInputError) as exc_info:
        compute_tax(Decimal("100.00"), "XX")
    assert "XX" in str(exc_info.value)


def test_result_types_and_decimal_places() -> None:
    breakdown = compute_tax(Decimal("100.00"), "DE")

    assert isinstance(breakdown, TaxBreakdown)
    assert isinstance(breakdown.rate, Decimal)
    assert isinstance(breakdown.taxable_amount, Decimal)
    assert isinstance(breakdown.tax, Decimal)
    assert isinstance(breakdown.total, Decimal)
    assert breakdown.taxable_amount.as_tuple().exponent == -2
    assert breakdown.tax.as_tuple().exponent == -2
    assert breakdown.total.as_tuple().exponent == -2
