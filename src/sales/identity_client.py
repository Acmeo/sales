"""HTTP client for the Identity totality.

Identity is a separate totality that validates session tokens. Sales
sends a token and receives the customer it represents.

  POST /v1/sessions/validate
    body: { "token": "<string>" }
    200 -> { "customer_id", "email", "country_code" }
    401 -> InvalidSession
    5xx -> IdentityUnavailable

No retries.
"""

from __future__ import annotations

from uuid import UUID

import httpx
from pydantic import BaseModel, ConfigDict, ValidationError

from sales.config import get_settings


class IdentityUnavailable(Exception):  # noqa: N818
    """Raised when Identity cannot be reached or returns 5xx."""


class IdentityProtocolError(Exception):
    """Raised when Identity returns a response that does not match the contract."""


class InvalidSession(Exception):  # noqa: N818
    """Raised when Identity rejects the token as invalid or expired."""


class Customer(BaseModel):
    model_config = ConfigDict(frozen=True)

    customer_id: UUID
    email: str
    country_code: str


def validate_session(token: str) -> Customer:
    if not token:
        raise InvalidSession("empty token")
    settings = get_settings()
    try:
        with httpx.Client(
            base_url=settings.identity_base_url,
            timeout=settings.identity_timeout_seconds,
        ) as client:
            response = client.post("/v1/sessions/validate", json={"token": token})
    except httpx.RequestError as exc:
        raise IdentityUnavailable(f"identity request failed: {exc}") from exc

    if response.status_code == 401:
        raise InvalidSession("session rejected by identity")
    if response.status_code >= 500:
        raise IdentityUnavailable(f"identity returned {response.status_code}")
    if response.status_code != 200:
        raise IdentityProtocolError(f"identity returned unexpected status {response.status_code}")
    try:
        return Customer.model_validate(response.json())
    except (ValueError, ValidationError) as exc:
        raise IdentityProtocolError(f"identity response invalid: {exc}") from exc
