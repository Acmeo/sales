"""Payment reconciliation for Sales.

The payment-handler closes PENDING orders left behind by place_order
when the gateway response was lost, unavailable, or arrived but the
follow-up transaction failed. For each PENDING payment, the handler
calls the gateway with the same idempotency key (payment.id) and the
same payment data; the gateway's idempotency guarantees a consistent
response. The handler then applies the corresponding transition or
leaves the payment as PENDING for the next pass.

This module is the second entry point of the Sales totality, alongside
sales-api. It is not a separate service: it reads and writes the same
tables that place_order reads and writes. The completeness guarantee
of Sales -- every order reaches CONFIRMED or CANCELLED in finite time --
emerges from place_order and payment-handler operating together over
the same database.

The loop and signal-handling entry point live elsewhere; this module
exposes pure orchestration functions for testability.
"""

from __future__ import annotations

from datetime import UTC, datetime
from enum import StrEnum

from sqlmodel import Session, select

from sales.clients import payment_gateway as payment_gateway_client
from sales.clients.payment_gateway import (
    PaymentDeclined,
    PaymentGatewayProtocolError,
    PaymentGatewayUnavailable,
)
from sales.inventory_reservation import (
    InventoryReservation,
    load_reservations_for_order,
)
from sales.order import Order, load_order_by_id
from sales.outbox import enqueue_event
from sales.payment_record import PaymentRecord, PaymentStatus


class PaymentHandlerInvariantError(Exception):
    """Raised when the handler is asked to process a payment whose state
    or relationships violate the handler's preconditions."""


class ProcessResult(StrEnum):
    CONFIRMED = "confirmed"
    CANCELLED = "cancelled"
    PENDING_RETRY = "pending_retry"


def process_pending_payment(session: Session, payment: PaymentRecord) -> ProcessResult:
    """Drive a single PENDING payment to a terminal state, or leave it.

    Loads the order and reservations, calls the gateway with the same
    idempotency key place_order would have used, and applies the
    resulting transition in a single transaction. Commits on success
    or cancellation; returns PENDING_RETRY (no commit) on transport
    failures so a later pass tries again.
    """
    if payment.status != PaymentStatus.PENDING:
        raise PaymentHandlerInvariantError(
            f"payment {payment.id} is not PENDING (status={payment.status})"
        )

    order = load_order_by_id(session, payment.order_id)
    if order is None:
        raise PaymentHandlerInvariantError(
            f"payment {payment.id} references missing order {payment.order_id}"
        )
    reservations = load_reservations_for_order(session, payment.order_id)
    if not reservations:
        raise PaymentHandlerInvariantError(
            f"payment {payment.id} has no reservations for order {payment.order_id}"
        )

    try:
        authorization = payment_gateway_client.authorize(
            amount=payment.amount,
            currency=payment.currency,
            payment_method_token=payment.payment_method_token,
            idempotency_key=payment.id,
        )
    except PaymentDeclined as exc:
        _apply_cancellation(
            session=session,
            order=order,
            reservations=reservations,
            payment=payment,
            decline_reason=exc.reason,
        )
        return ProcessResult.CANCELLED
    except (PaymentGatewayUnavailable, PaymentGatewayProtocolError):
        # No commit; the payment stays PENDING in DB. Next batch retries.
        return ProcessResult.PENDING_RETRY

    _apply_confirmation(
        session=session,
        order=order,
        reservations=reservations,
        payment=payment,
        authorization_reference=authorization.reference,
    )
    return ProcessResult.CONFIRMED


def process_pending_payments_batch(session: Session, batch_size: int = 10) -> list[ProcessResult]:
    """Scan PENDING payments and process each in turn.

    Uses SELECT FOR UPDATE SKIP LOCKED to allow multiple handler
    replicas without conflict (Postgres). SQLite ignores the clause
    silently; tests assume a single handler.
    """
    stmt = (
        select(PaymentRecord)
        .where(PaymentRecord.status == PaymentStatus.PENDING)
        .order_by(PaymentRecord.created_at)  # type: ignore[arg-type]
        .limit(batch_size)
        .with_for_update(skip_locked=True)
    )
    pending = list(session.exec(stmt))

    results: list[ProcessResult] = []
    for payment in pending:
        result = process_pending_payment(session, payment)
        results.append(result)
    return results


def _apply_confirmation(
    *,
    session: Session,
    order: Order,
    reservations: list[InventoryReservation],
    payment: PaymentRecord,
    authorization_reference: str,
) -> None:
    payment.authorize(authorization_reference)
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
            "customer_id": order.customer_id,
            "total": str(order.total),
            "currency": payment.currency,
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


def _apply_cancellation(
    *,
    session: Session,
    order: Order,
    reservations: list[InventoryReservation],
    payment: PaymentRecord,
    decline_reason: str,
) -> None:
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
