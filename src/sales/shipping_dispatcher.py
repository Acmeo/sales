"""Shipping dispatcher for Sales.

The shipping-dispatcher is the fourth Sales process. For each CONFIRMED
order without shipping arranged, it calls the external carrier with
the order id as idempotency key, persists the returned tracking
number, and emits a ShippingArranged event to the outbox.

Like payment-handler, this process polls the same database that
place_order writes to; it does not consume Redis Streams. Coordination
within Sales happens through shared tables, not events. Redis is only
used at the boundary toward other totalities (notifications,
analytics) via the outbox-relay.

The loop and signal-handling entry point live elsewhere; this module
exposes pure orchestration functions for testability.
"""

from __future__ import annotations

from datetime import UTC, datetime
from enum import StrEnum

from sqlmodel import Session, select

from sales.clients import shipping_carrier as shipping_carrier_client
from sales.clients.shipping_carrier import (
    ShipmentItem,
    ShippingCarrierProtocolError,
    ShippingCarrierUnavailable,
)
from sales.order import Order, OrderStatus
from sales.outbox import enqueue_event


class ShippingDispatcherInvariantError(Exception):
    """Raised when the dispatcher is asked to process an order whose state
    violates its preconditions."""


class DispatchResult(StrEnum):
    SHIPPED = "shipped"
    PENDING_RETRY = "pending_retry"


def process_confirmed_order(session: Session, order: Order) -> DispatchResult:
    """Arrange shipping for a single CONFIRMED order without tracking.

    Calls the carrier with order.id as idempotency key; on success,
    transitions the order via arrange_shipping(), emits ShippingArranged,
    commits. On carrier unavailability or protocol error, returns
    PENDING_RETRY without committing.
    """
    if order.status != OrderStatus.CONFIRMED:
        raise ShippingDispatcherInvariantError(
            f"order {order.id} is not CONFIRMED (status={order.status})"
        )
    if order.shipping_arranged_at is not None:
        raise ShippingDispatcherInvariantError(f"order {order.id} already has shipping arranged")

    shipment_items = [
        ShipmentItem(product_id=oi.product_id, quantity=oi.quantity) for oi in order.items
    ]

    try:
        shipment = shipping_carrier_client.arrange_shipment(
            order_id=order.id,
            customer_id=order.customer_id,
            items=shipment_items,
        )
    except (ShippingCarrierUnavailable, ShippingCarrierProtocolError):
        return DispatchResult.PENDING_RETRY

    order.arrange_shipping(shipment.tracking_number)
    enqueue_event(
        session,
        aggregate_type="Order",
        aggregate_id=str(order.id),
        event_type="ShippingArranged",
        payload={
            "order_id": str(order.id),
            "customer_id": order.customer_id,
            "tracking_number": shipment.tracking_number,
            "carrier_reference": shipment.carrier_reference,
            "estimated_delivery_at": shipment.estimated_delivery_at.isoformat(),
            "arranged_at": datetime.now(UTC).isoformat(),
        },
    )
    session.commit()
    return DispatchResult.SHIPPED


def process_pending_shipments_batch(session: Session, batch_size: int = 10) -> list[DispatchResult]:
    """Scan CONFIRMED orders without shipping arranged; process each.

    Uses SELECT FOR UPDATE SKIP LOCKED for multi-replica concurrency
    (Postgres). SQLite ignores the clause; tests assume a single
    dispatcher.
    """
    stmt = (
        select(Order)
        .where(Order.status == OrderStatus.CONFIRMED)
        .where(Order.shipping_arranged_at.is_(None))  # type: ignore[union-attr]
        .order_by(Order.created_at)  # type: ignore[arg-type]
        .limit(batch_size)
        .with_for_update(skip_locked=True)
    )
    pending = list(session.exec(stmt))

    results: list[DispatchResult] = []
    for order in pending:
        result = process_confirmed_order(session, order)
        results.append(result)
    return results
