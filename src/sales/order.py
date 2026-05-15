"""Order aggregate for the Sales totality.

Defines the Order and OrderItem SQLModel classes that together form the
Order aggregate. Business methods on Order (``confirm``, ``cancel``)
enforce status-transition invariants on the data the class holds; input
invariants on construction are enforced via pydantic v2 field validators.
"""

from datetime import UTC, datetime
from decimal import Decimal
from enum import Enum
from typing import Any

from pydantic import field_validator
from pydantic_core import InitErrorDetails, PydanticCustomError, ValidationError
from sqlmodel import Field, Relationship, SQLModel


class OrderStatus(str, Enum):
    PENDING = "PENDING"
    CONFIRMED = "CONFIRMED"
    CANCELLED = "CANCELLED"


class OrderStateError(Exception):
    """Raised when an Order is asked to transition from an invalid state."""


def _enforce_invariants(cls: type[SQLModel], data: dict[str, Any]) -> None:
    """Invoke ``@field_validator`` declarations and raise pydantic ``ValidationError``.

    SQLModel strips pydantic's built-in input validation for ``table=True``
    classes, so the declared field validators do not fire automatically on
    construction. This helper invokes each registered field validator
    manually against the constructor data and aggregates failures into a
    single ``ValidationError``, matching the behavior of a plain pydantic
    model.
    """
    errors: list[InitErrorDetails] = []
    for decorator in cls.__pydantic_decorators__.field_validators.values():
        for field_name in decorator.info.fields:
            if field_name not in data:
                continue
            value = data[field_name]
            try:
                decorator.func(value)
            except ValueError as exc:
                errors.append(
                    InitErrorDetails(
                        type=PydanticCustomError("value_error", str(exc)),
                        loc=(field_name,),
                        input=value,
                    )
                )
    if errors:
        raise ValidationError.from_exception_data(cls.__name__, errors)


class OrderItem(SQLModel, table=True):
    __tablename__ = "order_items"

    id: int | None = Field(default=None, primary_key=True)
    order_id: int = Field(foreign_key="orders.id", index=True)
    product_id: str = Field(index=True)
    product_name: str
    quantity: int
    unit_price: Decimal

    def __init__(self, **data: Any) -> None:
        _enforce_invariants(type(self), data)
        super().__init__(**data)

    @field_validator("product_id", "product_name")
    @classmethod
    def _non_empty_string(cls, value: str) -> str:
        if not value.strip():
            raise ValueError("must be a non-empty string")
        return value

    @field_validator("quantity")
    @classmethod
    def _positive_quantity(cls, value: int) -> int:
        if value <= 0:
            raise ValueError("must be strictly positive")
        return value

    @field_validator("unit_price")
    @classmethod
    def _positive_unit_price(cls, value: Decimal) -> Decimal:
        if value <= 0:
            raise ValueError("must be strictly positive")
        return value

    @property
    def line_total(self) -> Decimal:
        return self.unit_price * self.quantity


class Order(SQLModel, table=True):
    __tablename__ = "orders"

    id: int | None = Field(default=None, primary_key=True)
    customer_id: str = Field(index=True)
    status: OrderStatus = Field(default=OrderStatus.PENDING)
    subtotal: Decimal
    tax: Decimal
    total: Decimal
    created_at: datetime = Field(default_factory=lambda: datetime.now(UTC))
    confirmed_at: datetime | None = None
    cancelled_at: datetime | None = None

    items: list["OrderItem"] = Relationship(
        sa_relationship_kwargs={"cascade": "all, delete-orphan"},
    )

    def __init__(self, **data: Any) -> None:
        _enforce_invariants(type(self), data)
        super().__init__(**data)

    @field_validator("customer_id")
    @classmethod
    def _non_empty_customer_id(cls, value: str) -> str:
        if not value.strip():
            raise ValueError("customer_id must be a non-empty string")
        return value

    @field_validator("subtotal", "tax", "total")
    @classmethod
    def _non_negative_amount(cls, value: Decimal) -> Decimal:
        if value < 0:
            raise ValueError("must be non-negative")
        return value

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
