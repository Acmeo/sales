"""Place order use case — the atributive totality of Sales.

place_order terminates in one of three states:

  Success:        order=CONFIRMED, reservations=CONFIRMED,
                  payment=AUTHORIZED, OrderConfirmed emitted.
                  Function returns the Order.

  Cancellation:   order=CANCELLED, reservations=RELEASED,
                  payment=FAILED, OrderCancelled emitted.
                  Function re-raises PaymentDeclined.

  Pending:        order=PENDING, reservations=PENDING,
                  payment=PENDING, no event emitted.
                  Function propagates the exception that broke the flow.
                  The payment-handler process (see payment_handler.py)
                  reconciles pending payments by calling the gateway with
                  the payment's idempotency key, applies the resulting
                  transition, and drives the order to a terminal state.

The completeness guarantee — that every order reaches CONFIRMED or
CANCELLED in finite time — is offered by Sales as a totality
(place_order + payment-handler), not by place_order alone. Both
operate on the same database tables; this is not saga.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from typing import Any
from uuid import UUID

from sqlmodel import Session

from sales.clients import catalog as catalog_client
from sales.clients import identity as identity_client
from sales.clients import payment_gateway as payment_gateway_client
from sales.clients.payment_gateway import PaymentDeclined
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
    order_id: UUID | None = None,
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
    order_kwargs: dict[str, Any] = {
        "customer_id": customer.customer_id,
        "status": OrderStatus.PENDING,
        "subtotal": pricing_result.subtotal,
        "tax": tax_breakdown.tax,
        "total": tax_breakdown.total,
        "created_at": now,
    }
    # Only include id if the caller supplied one; otherwise let Order's
    # default_factory=uuid4 run. Passing id=None explicitly disables the
    # factory and persists a NULL primary key.
    if order_id is not None:
        order_kwargs["id"] = order_id
    order = Order(**order_kwargs)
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
        payment_method_token=payment_method_token,
        status=PaymentStatus.PENDING,
        created_at=now,
    )

    # First transaction: persist PENDING state.
    # After this commit, payment-handler can take over if anything
    # breaks before or during the gateway call.
    save_order(session, order)
    for reservation in reservations:
        save_reservation(session, reservation)
    save_payment(session, payment)
    session.commit()

    # Gateway call — outside any DB transaction.
    try:
        authorization = payment_gateway_client.authorize(
            amount=order.total,
            currency=currency,
            payment_method_token=payment_method_token,
            idempotency_key=payment.id,
        )
    except PaymentDeclined as exc:
        _compensate_declined_order(
            session=session,
            order=order,
            reservations=reservations,
            payment=payment,
            decline_reason=exc.reason,
        )
        raise

    # Second transaction: apply success transitions and emit event.
    # Any failure here rolls back to the PENDING state from the first
    # commit; payment-handler reconciles by querying the gateway with
    # payment.id (the same idempotency key) and applying the
    # resulting transition.
    try:
        payment.authorize(authorization.reference)
        for reservation in reservations:
            reservation.confirm()
        order.confirm()
        # Build the payload from the in-memory pricing/tax values rather
        # than re-reading order.* after the first commit, which would
        # trigger SQLAlchemy's expire-on-commit reload and lose the
        # original Decimal scale.
        enqueue_event(
            session,
            aggregate_type="Order",
            aggregate_id=str(order.id),
            event_type="OrderConfirmed",
            payload={
                "order_id": str(order.id),
                "customer_id": customer.customer_id,
                "total": str(tax_breakdown.total),
                "currency": currency,
                "items": [
                    {
                        "product_id": priced.product_id,
                        "quantity": priced.quantity,
                        "unit_price": str(priced.unit_price),
                    }
                    for priced in pricing_result.items
                ],
                "confirmed_at": datetime.now(UTC).isoformat(),
            },
        )
        session.commit()
    except Exception:
        session.rollback()
        raise

    return order


def _compensate_declined_order(
    *,
    session: Session,
    order: Order,
    reservations: list[InventoryReservation],
    payment: PaymentRecord,
    decline_reason: str,
) -> None:
    """Transition order/reservations/payment to terminal cancelled states.

    Called from place_order when the gateway responds 402. The order and
    its companions were already committed as PENDING in the first
    transaction; this function mutates them to their cancelled
    counterparts and commits.
    """
    payment.fail(decline_reason)
    for reservation in reservations:
        reservation.release()
    order.cancel()
    enqueue_event(
        session,
        aggregate_type="Order",
        aggregate_id=str(order.id),
        event_type="OrderCancelled",
        payload={
            "order_id": str(order.id),
            "customer_id": order.customer_id,
            "reason": "payment_declined",
            "decline_reason": decline_reason,
            "cancelled_at": datetime.now(UTC).isoformat(),
        },
    )
    session.commit()
