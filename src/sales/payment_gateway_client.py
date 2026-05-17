"""HTTP client for the external Payment Gateway.

The payment gateway is a third party, not a Sales-internal totality.
Sales sends an authorization request with an idempotency key so retries
at the orchestrator layer are safe.

  POST /v1/authorizations
    headers: Idempotency-Key: <uuid>
    body: { "amount", "currency", "payment_method_token" }
    200 -> { "authorization_id", "status": "authorized", "reference" }
    402 -> PaymentDeclined(reason)
    5xx -> PaymentGatewayUnavailable

Amounts are transmitted as decimal strings.
"""

from __future__ import annotations

from decimal import Decimal
from uuid import UUID

import httpx
from pydantic import BaseModel, ConfigDict, ValidationError

from sales.config import get_settings


class PaymentGatewayUnavailable(Exception):  # noqa: N818
    """Raised when the payment gateway cannot be reached or returns 5xx."""


class PaymentGatewayProtocolError(Exception):
    """Raised when the gateway returns a response that does not match the contract."""


class PaymentDeclined(Exception):  # noqa: N818
    """Raised when the gateway responds 402 with a decline reason."""

    def __init__(self, reason: str) -> None:
        super().__init__(f"payment declined: {reason}")
        self.reason = reason


class PaymentAuthorization(BaseModel):
    model_config = ConfigDict(frozen=True)

    authorization_id: UUID
    status: str
    reference: str


class _DeclineResponse(BaseModel):
    status: str
    reason: str


def authorize(
    *,
    amount: Decimal,
    currency: str,
    payment_method_token: str,
    idempotency_key: UUID,
) -> PaymentAuthorization:
    if amount <= 0:
        raise PaymentGatewayProtocolError("amount must be positive")
    if not currency:
        raise PaymentGatewayProtocolError("currency must not be empty")
    if not payment_method_token:
        raise PaymentGatewayProtocolError("payment_method_token must not be empty")

    settings = get_settings()
    body = {
        "amount": str(amount),
        "currency": currency,
        "payment_method_token": payment_method_token,
    }
    headers = {"Idempotency-Key": str(idempotency_key)}
    try:
        with httpx.Client(
            base_url=settings.payment_gateway_base_url,
            timeout=settings.payment_gateway_timeout_seconds,
        ) as client:
            response = client.post("/v1/authorizations", json=body, headers=headers)
    except httpx.RequestError as exc:
        raise PaymentGatewayUnavailable(f"gateway request failed: {exc}") from exc

    if response.status_code == 402:
        try:
            decline = _DeclineResponse.model_validate(response.json())
        except (ValueError, ValidationError) as exc:
            raise PaymentGatewayProtocolError(f"gateway decline response invalid: {exc}") from exc
        raise PaymentDeclined(decline.reason)
    if response.status_code >= 500:
        raise PaymentGatewayUnavailable(f"gateway returned {response.status_code}")
    if response.status_code != 200:
        raise PaymentGatewayProtocolError(
            f"gateway returned unexpected status {response.status_code}"
        )
    try:
        return PaymentAuthorization.model_validate(response.json())
    except (ValueError, ValidationError) as exc:
        raise PaymentGatewayProtocolError(f"gateway response invalid: {exc}") from exc
