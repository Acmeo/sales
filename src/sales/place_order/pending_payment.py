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

from datetime import UTC, datetime, timedelta
from enum import StrEnum

from sqlmodel import Session, select

from sales.clients.payment_gateway import (
    PaymentDeclined,
    PaymentGatewayProtocolError,
    PaymentGatewayUnavailable,
    authorize,
)
from sales.models import (
    InventoryReservation,
    Order,
    PaymentRecord,
    PaymentStatus,
    enqueue_event,
    load_order_by_id,
    load_reservations_for_order,
    release_stock,
)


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
        authorization = authorize(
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


# Grace window: the handler ignores PaymentRecord rows that are younger
# than this. sales-api creates the row as PENDING and *then* calls the
# gateway out-of-transaction; without a grace window, the handler can
# pick up that same row mid-call and race sales-api to the next
# transition. The gateway's Idempotency-Key prevents double charge, but
# nothing prevents both sides from attempting the follow-up DB
# transition. A simple age filter is enough for this reference: if a
# row is older than this window, sales-api must have either committed a
# terminal transition (in which case status != PENDING and we skip it
# anyway) or crashed before doing so (in which case handing it to the
# handler is exactly the recovery semantics we want). A real deployment
# may prefer a lease column (processing_by / processing_until); the
# simpler choice keeps the demo small while making the race safe in
# practice. Kept generous (10s) so a slow gateway call inside sales-api
# never collides with the handler.
PENDING_PAYMENT_GRACE_SECONDS = 10


def process_pending_payments_batch(session: Session, batch_size: int = 10) -> list[ProcessResult]:
    """Scan PENDING payments older than the grace window and process them.

    Uses SELECT FOR UPDATE SKIP LOCKED to allow multiple handler
    replicas without conflict (Postgres). SQLite ignores the clause
    silently; tests assume a single handler.

    The created_at filter is what keeps sales-api and the handler from
    racing each other on the same PaymentRecord -- see the comment on
    PENDING_PAYMENT_GRACE_SECONDS above.
    """
    cutoff = datetime.now(UTC) - timedelta(seconds=PENDING_PAYMENT_GRACE_SECONDS)
    stmt = (
        select(PaymentRecord)
        .where(PaymentRecord.status == PaymentStatus.PENDING)
        .where(PaymentRecord.created_at < cutoff)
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
        entity_type="Order",
        entity_id=str(order.id),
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
        # Return the previously decremented Sales-internal stock so the
        # cancelled order does not eat into future placement capacity.
        release_stock(
            session,
            product_id=reservation.product_id,
            quantity=reservation.quantity,
        )
    order.cancel()
    enqueue_event(
        session,
        entity_type="Order",
        entity_id=str(order.id),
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
