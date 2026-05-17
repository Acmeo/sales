"""HTTP client for the Catalog totality.

Catalog is a separate totality serving prices and availability. Sales
queries it read-only over HTTP. This module defines the contract:

  GET /v1/prices?product_id=<uuid>(&product_id=<uuid>)*
    -> { "prices": [ { "product_id", "product_name", "amount", "currency" }, ... ] }

  GET /v1/availability?product_id=<uuid>(&product_id=<uuid>)*
    -> { "availability": [ { "product_id", "available" }, ... ] }

Amounts are transmitted as decimal strings to preserve precision.
No retries are performed at this layer; failures surface as exceptions
for the orchestrator to handle.
"""

from __future__ import annotations

from decimal import Decimal
from uuid import UUID

import httpx
from pydantic import BaseModel, ConfigDict, ValidationError

from sales.config import get_settings


class CatalogUnavailable(Exception):  # noqa: N818
    """Raised when the Catalog service cannot be reached or returns 5xx."""


class CatalogProtocolError(Exception):
    """Raised when Catalog returns a response that does not match the contract."""


class ProductPrice(BaseModel):
    model_config = ConfigDict(frozen=True)

    product_id: UUID
    product_name: str
    amount: Decimal
    currency: str


class ProductAvailability(BaseModel):
    model_config = ConfigDict(frozen=True)

    product_id: UUID
    available: int


class _PricesResponse(BaseModel):
    prices: list[ProductPrice]


class _AvailabilityResponse(BaseModel):
    availability: list[ProductAvailability]


def fetch_prices(product_ids: list[UUID]) -> list[ProductPrice]:
    if not product_ids:
        return []
    settings = get_settings()
    params: list[tuple[str, str | int | float | bool | None]] = [
        ("product_id", str(pid)) for pid in product_ids
    ]
    try:
        with httpx.Client(
            base_url=settings.catalog_base_url,
            timeout=settings.catalog_timeout_seconds,
        ) as client:
            response = client.get("/v1/prices", params=params)
    except httpx.RequestError as exc:
        raise CatalogUnavailable(f"catalog request failed: {exc}") from exc

    if response.status_code >= 500:
        raise CatalogUnavailable(f"catalog returned {response.status_code}")
    if response.status_code != 200:
        raise CatalogProtocolError(f"catalog returned unexpected status {response.status_code}")
    try:
        return _PricesResponse.model_validate(response.json()).prices
    except (ValueError, ValidationError) as exc:
        raise CatalogProtocolError(f"catalog response invalid: {exc}") from exc


def fetch_availability(product_ids: list[UUID]) -> list[ProductAvailability]:
    if not product_ids:
        return []
    settings = get_settings()
    params: list[tuple[str, str | int | float | bool | None]] = [
        ("product_id", str(pid)) for pid in product_ids
    ]
    try:
        with httpx.Client(
            base_url=settings.catalog_base_url,
            timeout=settings.catalog_timeout_seconds,
        ) as client:
            response = client.get("/v1/availability", params=params)
    except httpx.RequestError as exc:
        raise CatalogUnavailable(f"catalog request failed: {exc}") from exc

    if response.status_code >= 500:
        raise CatalogUnavailable(f"catalog returned {response.status_code}")
    if response.status_code != 200:
        raise CatalogProtocolError(f"catalog returned unexpected status {response.status_code}")
    try:
        return _AvailabilityResponse.model_validate(response.json()).availability
    except (ValueError, ValidationError) as exc:
        raise CatalogProtocolError(f"catalog response invalid: {exc}") from exc
