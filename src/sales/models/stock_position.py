"""Sales-internal stock position.

Catalog is the master of physical inventory (``stock_on_hand`` per product
in the catalog repo). Sales keeps its own per-product available counter
here so a `place_order` flow can **transactionally** reserve the stock it
is about to commit without leaving an oversell window open between
"reading availability from catalog" and "writing a reservation row".

The atomicity primitive is a conditional `UPDATE`:

    UPDATE sales_stock_positions
       SET available = available - :qty
     WHERE product_id = :product_id
       AND available >= :qty

If the row is missing or the check fails, no rows are updated and the
caller gets ``False``. Two concurrent place_orders racing for the same
product see this as a serial sequence: one succeeds with rowcount=1, the
other with rowcount=0. There is no need for ``SELECT FOR UPDATE`` because
the row is never read-then-written; the predicate is part of the write.

This is the same principle the rest of Sales applies: aggregates inside
one totality coordinate through local transactions on shared state, not
through saga / compensation across services. The compensation logic that
DOES exist (``release_stock``) is the inverse half of the reservation:
when an order is cancelled (declined gateway, etc.), the previously
decremented amount is added back.

Catalog → Sales stock seeding is, in this reference, done by the
initial migration with a value matching catalog's own seed. In a real
deployment you would have a periodic sync (or a stock-replenishment
event the consumer projects), but that mechanism is orthogonal to the
attributive-totality argument and is intentionally out of scope here.
"""

from __future__ import annotations

from typing import Any

from sqlalchemy import update
from sqlmodel import Field, Session, SQLModel


class StockPositionInvariantError(Exception):
    """Raised when a SalesStockPosition would be constructed with invalid data."""


class SalesStockPosition(SQLModel, table=True):
    __tablename__ = "sales_stock_positions"

    product_id: str = Field(primary_key=True)
    available: int = Field(default=0)

    def __init__(self, **data: Any) -> None:
        product_id = data.get("product_id", "")
        if not (isinstance(product_id, str) and product_id.strip()):
            raise StockPositionInvariantError("product_id must be non-empty")
        available = data.get("available", 0)
        if available < 0:
            raise StockPositionInvariantError("available must be non-negative")
        super().__init__(**data)


def try_reserve_stock(session: Session, *, product_id: str, quantity: int) -> bool:
    """Atomically decrement Sales' available stock by ``quantity``.

    Returns True if the decrement succeeded (rowcount=1), False if the
    row does not exist or its ``available`` is below ``quantity``. The
    predicate sits inside the UPDATE statement so there is no read /
    write window; concurrent callers see a serial outcome.

    Caller commits.
    """
    if quantity <= 0:
        raise StockPositionInvariantError("quantity must be strictly positive")
    stmt = (
        update(SalesStockPosition)
        .where(SalesStockPosition.product_id == product_id)  # type: ignore[arg-type]
        .where(SalesStockPosition.available >= quantity)  # type: ignore[arg-type]
        .values(available=SalesStockPosition.available - quantity)
    )
    result = session.exec(stmt)
    return bool(result.rowcount > 0)


def release_stock(session: Session, *, product_id: str, quantity: int) -> None:
    """Add ``quantity`` back to Sales' available stock for ``product_id``.

    Called on cancellation paths (decline, expiration). Caller commits.
    Idempotent at the row level: the UPDATE is unconditional, but the
    callers (decline / expire) only run once per reservation.
    """
    if quantity <= 0:
        raise StockPositionInvariantError("quantity must be strictly positive")
    stmt = (
        update(SalesStockPosition)
        .where(SalesStockPosition.product_id == product_id)  # type: ignore[arg-type]
        .values(available=SalesStockPosition.available + quantity)
    )
    session.exec(stmt)


def get_available(session: Session, product_id: str) -> int | None:
    """Return current available stock for ``product_id`` or None if missing.

    Used by tests; not used by the hot path.
    """
    row = session.get(SalesStockPosition, product_id)
    if row is None:
        return None
    return row.available
