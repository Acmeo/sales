"""Domain models for the Sales totality.

These classes serve two roles simultaneously: they carry the business
logic of the domain (methods enforcing invariants like confirm(),
cancel(), authorize(), fail(), release(), arrange_shipping()) AND they
declare how that data is persisted in Postgres (column types, foreign
keys, indexes, defaults). This is deliberate.

The ORM (SQLModel/SQLAlchemy) exists precisely to fuse the application
model with the persistence model. Keeping them as separate classes
linked by a mapper would mean:

  - more code (model + record + mapper).
  - data marshalling on every read and write.
  - more surface for bugs (mapper drift).
  - solving a problem that does not exist here (the domain shape and
    the persistence shape do not diverge).

The wire model (HTTP/JSON) is a different matter and IS kept separate
in sales.api.schemas and in event payloads: it crosses the boundary
toward other totalities and can version independently.
"""

from sales.models.inventory_reservation import (
    InventoryReservation,
    InventoryReservationInvariantError,
    InventoryReservationStateError,
    ReservationStatus,
    load_reservation_by_id,
    load_reservations_for_order,
    save_reservation,
)
from sales.models.order import (
    Order,
    OrderInvariantError,
    OrderItem,
    OrderStateError,
    OrderStatus,
    load_order_by_id,
    save_order,
)
from sales.models.outbox import (
    OutboxEvent,
    OutboxInvariantError,
    OutboxStateError,
    count_unpublished_events,
    enqueue_event,
    load_unpublished_events,
)
from sales.models.payment_record import (
    PaymentRecord,
    PaymentRecordInvariantError,
    PaymentRecordStateError,
    PaymentStatus,
    load_payment_by_id,
    load_payment_for_order,
    save_payment,
)
from sales.models.client_request_idempotency import (
    ClientRequestIdempotency,
    ClientRequestIdempotencyInvariantError,
    load_idempotent_response,
    store_idempotent_response,
)
from sales.models.stock_position import (
    SalesStockPosition,
    StockPositionInvariantError,
    get_available,
    release_stock,
    try_reserve_stock,
)

__all__ = [
    "ClientRequestIdempotency",
    "ClientRequestIdempotencyInvariantError",
    "InventoryReservation",
    "InventoryReservationInvariantError",
    "InventoryReservationStateError",
    "Order",
    "OrderInvariantError",
    "OrderItem",
    "OrderStateError",
    "OrderStatus",
    "OutboxEvent",
    "OutboxInvariantError",
    "OutboxStateError",
    "PaymentRecord",
    "PaymentRecordInvariantError",
    "PaymentRecordStateError",
    "PaymentStatus",
    "ReservationStatus",
    "SalesStockPosition",
    "StockPositionInvariantError",
    "count_unpublished_events",
    "enqueue_event",
    "get_available",
    "load_idempotent_response",
    "load_order_by_id",
    "load_payment_by_id",
    "load_payment_for_order",
    "load_reservation_by_id",
    "load_reservations_for_order",
    "load_unpublished_events",
    "release_stock",
    "save_order",
    "save_payment",
    "save_reservation",
    "store_idempotent_response",
    "try_reserve_stock",
]
