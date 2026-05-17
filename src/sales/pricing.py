"""Pricing module for the Sales totality.

Computes the priced state of a set of cart items, applying any active
promotions (in this iteration: a single optional percentage discount).
This module does not persist anything, does not consume ``Order`` or
``OrderItem`` instances, and has no knowledge of the database. Its
inputs and outputs are plain ``frozen`` dataclasses so the calculation
remains decoupled from the persistence schema and trivially testable.
"""

from dataclasses import dataclass
from decimal import ROUND_HALF_UP, Decimal


class PricingInputError(Exception):
    """Raised when pricing input violates an invariant."""


@dataclass(frozen=True)
class CartItemInput:
    product_id: str
    product_name: str
    quantity: int
    unit_price: Decimal


@dataclass(frozen=True)
class PricedItem:
    product_id: str
    product_name: str
    quantity: int
    unit_price: Decimal
    line_total: Decimal


@dataclass(frozen=True)
class PricingResult:
    items: tuple[PricedItem, ...]
    subtotal_before_discount: Decimal
    discount_amount: Decimal
    subtotal: Decimal


_TWO_PLACES = Decimal("0.01")


def _quantize(value: Decimal) -> Decimal:
    return value.quantize(_TWO_PLACES, rounding=ROUND_HALF_UP)


def apply_pricing(
    items: list[CartItemInput],
    discount_percent: Decimal | None = None,
) -> PricingResult:
    """Compute the priced state of a cart.

    The function validates inputs, computes line totals, sums them into
    ``subtotal_before_discount``, optionally applies a percentage discount,
    and returns the resulting ``subtotal``. All monetary values are rounded
    to two decimal places with ROUND_HALF_UP.
    """
    if not items:
        raise PricingInputError("cart cannot be empty")

    if discount_percent is not None:
        if not isinstance(discount_percent, Decimal):
            raise PricingInputError("discount_percent must be a Decimal")
        if discount_percent < Decimal("0") or discount_percent > Decimal("100"):
            raise PricingInputError("discount_percent must be between 0 and 100")

    priced_items: list[PricedItem] = []
    for index, item in enumerate(items):
        if not (isinstance(item.product_id, str) and item.product_id.strip()):
            raise PricingInputError(f"item[{index}] product_id must be non-empty")
        if not (isinstance(item.product_name, str) and item.product_name.strip()):
            raise PricingInputError(f"item[{index}] product_name must be non-empty")
        if item.quantity <= 0:
            raise PricingInputError(f"item[{index}] quantity must be strictly positive")
        if item.unit_price <= Decimal("0"):
            raise PricingInputError(f"item[{index}] unit_price must be strictly positive")

        line_total = _quantize(item.unit_price * Decimal(item.quantity))
        priced_items.append(
            PricedItem(
                product_id=item.product_id,
                product_name=item.product_name,
                quantity=item.quantity,
                unit_price=item.unit_price,
                line_total=line_total,
            )
        )

    subtotal_before_discount = _quantize(sum((p.line_total for p in priced_items), Decimal("0")))

    if discount_percent is None or discount_percent == Decimal("0"):
        discount_amount = Decimal("0.00")
        subtotal = subtotal_before_discount
    else:
        discount_amount = _quantize(subtotal_before_discount * discount_percent / Decimal("100"))
        subtotal = _quantize(subtotal_before_discount - discount_amount)

    return PricingResult(
        items=tuple(priced_items),
        subtotal_before_discount=subtotal_before_discount,
        discount_amount=discount_amount,
        subtotal=subtotal,
    )
