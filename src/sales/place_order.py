"""Place order use case — the atributive totality of Sales.

This module orchestrates the place_order flow: identity validation,
catalog lookup, pricing, taxation, persistence, payment authorization,
state transitions, and outbox emission. It is the function that gives
Sales its identity; everything else in the repo exists to support it.

The happy path assumes preconditions hold (catalog has every requested
product, availability is sufficient, customer is in a tax-supported
jurisdiction, gateway authorizes). Preconditions failing produces a
specific exception before any DB write. Failures after the DB has
been touched currently propagate raw; compensation is added in a
subsequent step.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from decimal import Decimal

from sqlmodel import Session

from sales import catalog_client, identity_client, payment_gateway_client
from sales.inventory_reservation import (
    InventoryReservation,
    ReservationStatus,
    save_reservation,
)
from sales.order import Order, OrderItem, OrderStatus, save_order
from sales.outbox import enqueue_event
from sales.payment_record import PaymentRecord, PaymentStatus, save_payment
from sales.pricing import CartItemInput, apply_pricing
from sales.tax import compute_tax

RESERVATION_TTL = timedelta(minutes=15)


class ProductNotInCatalog(Exception):  # noqa: N818
    """Raised when a requested product_id is not in the catalog response."""


class InsufficientAvailability(Exception):  # noqa: N818
    """Raised when catalog reports availability below requested quantity."""


class CurrencyMismatch(Exception):  # noqa: N818
    """Raised when products in the cart are priced in mixed currencies."""


@dataclass(frozen=True)
class OrderRequestItem:
    """Cart input from the caller — only what the client knows.

    Price and product name are resolved against Catalog inside place_order;
    they are not part of the request shape because the client does not know
    them authoritatively.
    """

    product_id: str
    quantity: int


def place_order(
    *,
    session: Session,
    session_token: str,
    items: list[OrderRequestItem],
    payment_method_token: str,
    discount_percent: Decimal | None = None,
) -> Order:
    if not items:
        raise InsufficientAvailability("cart is empty")

    customer = identity_client.validate_session(session_token)

    product_ids = [item.product_id for item in items]
    prices = catalog_client.fetch_prices(product_ids)
    availability = catalog_client.fetch_availability(product_ids)

    prices_by_id = {p.product_id: p for p in prices}
    availability_by_id = {a.product_id: a for a in availability}

    for item in items:
        if item.product_id not in prices_by_id:
            raise ProductNotInCatalog(f"product not priced by catalog: {item.product_id}")
        if item.product_id not in availability_by_id:
            raise ProductNotInCatalog(
                f"product availability missing from catalog: {item.product_id}"
            )
        available = availability_by_id[item.product_id].available
        if available < item.quantity:
            raise InsufficientAvailability(
                f"product {item.product_id}: requested {item.quantity}, available {available}"
            )

    currencies = {prices_by_id[item.product_id].currency for item in items}
    if len(currencies) > 1:
        raise CurrencyMismatch(f"mixed currencies in cart: {sorted(currencies)}")
    currency = next(iter(currencies))

    cart_items = [
        CartItemInput(
            product_id=item.product_id,
            product_name=prices_by_id[item.product_id].product_name,
            quantity=item.quantity,
            unit_price=prices_by_id[item.product_id].amount,
        )
        for item in items
    ]
    pricing_result = apply_pricing(cart_items, discount_percent=discount_percent)

    tax_breakdown = compute_tax(pricing_result.subtotal, customer.country_code)

    now = datetime.now(UTC)
    order = Order(
        customer_id=customer.customer_id,
        status=OrderStatus.PENDING,
        subtotal=pricing_result.subtotal,
        tax=tax_breakdown.tax,
        total=tax_breakdown.total,
        created_at=now,
    )
    for priced in pricing_result.items:
        order.items.append(
            OrderItem(
                order_id=order.id,
                product_id=priced.product_id,
                product_name=priced.product_name,
                quantity=priced.quantity,
                unit_price=priced.unit_price,
            )
        )

    reservations = [
        InventoryReservation(
            order_id=order.id,
            product_id=item.product_id,
            quantity=item.quantity,
            status=ReservationStatus.PENDING,
            created_at=now,
            expires_at=now + RESERVATION_TTL,
        )
        for item in items
    ]

    payment = PaymentRecord(
        order_id=order.id,
        amount=order.total,
        currency=currency,
        status=PaymentStatus.PENDING,
        created_at=now,
    )

    save_order(session, order)
    for reservation in reservations:
        save_reservation(session, reservation)
    save_payment(session, payment)

    authorization = payment_gateway_client.authorize(
        amount=order.total,
        currency=currency,
        payment_method_token=payment_method_token,
        idempotency_key=payment.id,
    )

    payment.authorize(authorization.reference)
    for reservation in reservations:
        reservation.confirm()
    order.confirm()

    enqueue_event(
        session,
        aggregate_type="Order",
        aggregate_id=str(order.id),
        event_type="OrderConfirmed",
        payload={
            "order_id": str(order.id),
            "customer_id": customer.customer_id,
            "total": str(order.total),
            "currency": currency,
            "items": [
                {
                    "product_id": oi.product_id,
                    "quantity": oi.quantity,
                    "unit_price": str(oi.unit_price),
                }
                for oi in order.items
            ],
            "confirmed_at": datetime.now(UTC).isoformat(),
        },
    )

    session.commit()
    return order
