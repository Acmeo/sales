"""HTTP client for the external shipping carrier.

The carrier is a third party. Sales sends a shipment request with an
idempotency key (the order id) so retries are safe -- calling the same
order twice returns the same tracking number.

  POST /v1/shipments
    headers: Idempotency-Key: <order_id>
    body: { order_id, customer_id, items: [{product_id, quantity}] }
    200 -> { tracking_number, carrier_reference, estimated_delivery_at }
    5xx -> ShippingCarrierUnavailable
    other non-2xx -> ShippingCarrierProtocolError

The carrier resolves the delivery address from customer_id internally.
"""

from __future__ import annotations

from datetime import datetime
from uuid import UUID

import httpx
from pydantic import BaseModel, ConfigDict, ValidationError

from sales.config import get_settings


class ShippingCarrierUnavailable(Exception):  # noqa: N818
    """Raised when the carrier cannot be reached or returns 5xx."""


class ShippingCarrierProtocolError(Exception):
    """Raised when the carrier returns a response that does not match the contract."""


class ShipmentItem(BaseModel):
    model_config = ConfigDict(frozen=True)

    product_id: str
    quantity: int


class Shipment(BaseModel):
    model_config = ConfigDict(frozen=True)

    tracking_number: str
    carrier_reference: str
    estimated_delivery_at: datetime


def arrange_shipment(
    *,
    order_id: UUID,
    customer_id: str,
    items: list[ShipmentItem],
) -> Shipment:
    if not items:
        raise ShippingCarrierProtocolError("items must not be empty")

    settings = get_settings()
    body = {
        "order_id": str(order_id),
        "customer_id": customer_id,
        "items": [item.model_dump() for item in items],
    }
    headers = {"Idempotency-Key": str(order_id)}
    try:
        with httpx.Client(
            base_url=settings.shipping_carrier_base_url,
            timeout=settings.shipping_carrier_timeout_seconds,
        ) as client:
            response = client.post("/v1/shipments", json=body, headers=headers)
    except httpx.RequestError as exc:
        raise ShippingCarrierUnavailable(f"carrier request failed: {exc}") from exc

    if response.status_code >= 500:
        raise ShippingCarrierUnavailable(f"carrier returned {response.status_code}")
    if response.status_code != 200:
        raise ShippingCarrierProtocolError(
            f"carrier returned unexpected status {response.status_code}"
        )
    try:
        return Shipment.model_validate(response.json())
    except (ValueError, ValidationError) as exc:
        raise ShippingCarrierProtocolError(f"carrier response invalid: {exc}") from exc
