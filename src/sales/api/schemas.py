"""Pydantic request/response schemas for the Sales HTTP API.

These models define the wire format only. Domain-to-wire mapping lives
in `OrderResponse.from_order`; reverse mapping (wire-to-domain) is
trivial enough to stay inline in the router.
"""

from __future__ import annotations

from datetime import datetime
from decimal import ROUND_HALF_UP, Decimal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field

from sales.models import Order, OrderStatus


class OrderItemRequest(BaseModel):
    product_id: str = Field(min_length=1)
    quantity: int = Field(ge=1)


class PlaceOrderRequest(BaseModel):
    items: list[OrderItemRequest] = Field(min_length=1)
    payment_method_token: str = Field(min_length=1)
    discount_percent: Decimal | None = None


class OrderItemResponse(BaseModel):
    model_config = ConfigDict(frozen=True)

    product_id: str
    product_name: str
    quantity: int
    unit_price: Decimal


class OrderResponse(BaseModel):
    model_config = ConfigDict(frozen=True)

    order_id: UUID
    customer_id: str
    status: OrderStatus
    subtotal: Decimal
    tax: Decimal
    total: Decimal
    currency: str
    items: list[OrderItemResponse]
    created_at: datetime

    @classmethod
    def from_order(cls, order: Order, currency: str) -> OrderResponse:
        # Quantize money Decimals to two places. Some DB roundtrips
        # (notably SQLite) re-hydrate Decimal columns with trailing
        # zeros; the wire form must remain canonical regardless.
        return cls(
            order_id=order.id,
            customer_id=order.customer_id,
            status=order.status,
            subtotal=_q2(order.subtotal),
            tax=_q2(order.tax),
            total=_q2(order.total),
            currency=currency,
            items=[
                OrderItemResponse(
                    product_id=oi.product_id,
                    product_name=oi.product_name,
                    quantity=oi.quantity,
                    unit_price=_q2(oi.unit_price),
                )
                for oi in order.items
            ],
            created_at=order.created_at,
        )


_TWO_PLACES = Decimal("0.01")


def _q2(value: Decimal) -> Decimal:
    return value.quantize(_TWO_PLACES, rounding=ROUND_HALF_UP)
