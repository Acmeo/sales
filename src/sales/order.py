"""Order aggregate for the Sales totality.

Defines the Order and OrderItem SQLModel classes that together form the
Order aggregate. Business methods on Order (``confirm``, ``cancel``)
enforce status-transition invariants on the data the class holds;
construction invariants are enforced directly in ``__init__`` because
SQLModel ``table=True`` classes bypass pydantic's validation chain
(both ``@field_validator`` and ``@model_validator(mode='before')`` are
silently skipped).
"""

from datetime import UTC, datetime
from decimal import Decimal
from enum import Enum
from typing import Any, Optional
from uuid import UUID, uuid4

from sqlalchemy.orm import selectinload
from sqlmodel import Field, Relationship, Session, SQLModel, select


class OrderStatus(str, Enum):
    PENDING = "PENDING"
    CONFIRMED = "CONFIRMED"
    CANCELLED = "CANCELLED"


class OrderStateError(Exception):
    """Raised when an Order is asked to transition from an invalid state."""


class OrderInvariantError(Exception):
    """Raised when Order or OrderItem construction violates an invariant."""


class OrderItem(SQLModel, table=True):
    __tablename__ = "order_items"

    id: UUID = Field(default_factory=uuid4, primary_key=True)
    order_id: UUID = Field(foreign_key="orders.id", index=True)
    product_id: str = Field(index=True)
    product_name: str
    quantity: int
    unit_price: Decimal

    order: Optional["Order"] = Relationship(back_populates="items")

    def __init__(self, **data: Any) -> None:
        for field in ("product_id", "product_name"):
            value = data.get(field, "")
            if not (isinstance(value, str) and value.strip()):
                raise OrderInvariantError(f"{field} must be non-empty")
        quantity = data.get("quantity")
        if quantity is not None and quantity <= 0:
            raise OrderInvariantError("quantity must be strictly positive")
        unit_price = data.get("unit_price")
        if unit_price is not None and unit_price <= 0:
            raise OrderInvariantError("unit_price must be strictly positive")
        super().__init__(**data)

    @property
    def line_total(self) -> Decimal:
        return self.unit_price * self.quantity


class Order(SQLModel, table=True):
    __tablename__ = "orders"

    id: UUID = Field(default_factory=uuid4, primary_key=True)
    customer_id: str = Field(index=True)
    status: OrderStatus = Field(default=OrderStatus.PENDING)
    subtotal: Decimal
    tax: Decimal
    total: Decimal
    created_at: datetime = Field(default_factory=lambda: datetime.now(UTC))
    confirmed_at: datetime | None = None
    cancelled_at: datetime | None = None
    shipping_arranged_at: datetime | None = None
    shipping_tracking_number: str | None = Field(default=None, max_length=128)

    items: list["OrderItem"] = Relationship(
        back_populates="order",
        sa_relationship_kwargs={"cascade": "all, delete-orphan"},
    )

    def __init__(self, **data: Any) -> None:
        customer_id = data.get("customer_id", "")
        if not (isinstance(customer_id, str) and customer_id.strip()):
            raise OrderInvariantError("customer_id must be non-empty")
        for field in ("subtotal", "tax", "total"):
            value = data.get(field)
            if value is not None and value < 0:
                raise OrderInvariantError(f"{field} must be non-negative")
        super().__init__(**data)

    def confirm(self) -> None:
        if self.status != OrderStatus.PENDING:
            raise OrderStateError(f"Cannot confirm order in status {self.status.value}")
        self.status = OrderStatus.CONFIRMED
        self.confirmed_at = datetime.now(UTC)

    def cancel(self) -> None:
        if self.status == OrderStatus.CANCELLED:
            raise OrderStateError("Order is already cancelled")
        self.status = OrderStatus.CANCELLED
        self.cancelled_at = datetime.now(UTC)

    def arrange_shipping(self, tracking_number: str) -> None:
        if self.status != OrderStatus.CONFIRMED:
            raise OrderStateError(
                f"cannot arrange shipping for order in status {self.status.value}"
            )
        if self.shipping_arranged_at is not None:
            raise OrderStateError(
                f"order {self.id} already has shipping arranged at {self.shipping_arranged_at}"
            )
        if not (isinstance(tracking_number, str) and tracking_number.strip()):
            raise OrderInvariantError("tracking_number must not be empty")
        self.shipping_arranged_at = datetime.now(UTC)
        self.shipping_tracking_number = tracking_number


def save_order(session: Session, order: Order) -> None:
    """Persist a new or modified order. Caller is responsible for commit.

    Cascade on the items relationship handles OrderItem rows.
    """
    session.add(order)
    session.flush()


def load_order_by_id(session: Session, order_id: UUID) -> Order | None:
    """Load an order by id with items eagerly loaded. Returns None if absent."""
    stmt = select(Order).where(Order.id == order_id).options(selectinload(Order.items))  # type: ignore[arg-type]
    return session.exec(stmt).one_or_none()
