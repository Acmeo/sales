"""Place order — the atributive totality of Sales.

place_order is the only use case of Sales. It spans three phases:

  - order_flow.place_order(...): the synchronous initial phase.
    Returns the Order if it reached a terminal state synchronously
    (CONFIRMED on payment success, CANCELLED on PaymentDeclined);
    propagates the exception that left the order in PENDING for
    asynchronous completion.

  - pending_payment.process_pending_payment(...) and
    process_pending_payments_batch(...): the asynchronous phase that
    closes payments left PENDING when the gateway response was lost
    or arrived after a failure in the follow-up transaction.

  - shipping.process_confirmed_order(...) and
    process_pending_shipments_batch(...): the asynchronous phase that
    arranges shipping with the external carrier after the order is
    CONFIRMED.

Conceptually all three are the same use case at different moments,
driven by different processes over the same database. The
completeness guarantee — every order reaches CONFIRMED or CANCELLED
or SHIPPED in finite time — is offered by Sales as a totality, not
by any single phase.
"""

from sales.place_order.order_flow import (
    RESERVATION_TTL,
    CurrencyMismatch,
    InsufficientAvailability,
    OrderRequestItem,
    ProductNotInCatalog,
    place_order,
)
from sales.place_order.pending_payment import (
    PaymentHandlerInvariantError,
    ProcessResult,
    process_pending_payment,
    process_pending_payments_batch,
)
from sales.place_order.shipping import (
    DispatchResult,
    ShippingDispatcherInvariantError,
    process_confirmed_order,
    process_pending_shipments_batch,
)

__all__ = [
    "CurrencyMismatch",
    "DispatchResult",
    "InsufficientAvailability",
    "OrderRequestItem",
    "PaymentHandlerInvariantError",
    "ProcessResult",
    "ProductNotInCatalog",
    "RESERVATION_TTL",
    "ShippingDispatcherInvariantError",
    "place_order",
    "process_confirmed_order",
    "process_pending_payment",
    "process_pending_payments_batch",
    "process_pending_shipments_batch",
]
