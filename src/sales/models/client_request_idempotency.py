"""Client-side idempotency at the public boundary of Sales.

The HTTP frontier (browser/mobile/internal callers → sales-api) is a
real boundary in the totality sense: HTTP retries are inevitable
(network blips, mobile reconnects, proxies that re-fire on timeout).
A POST that creates an Order is by definition non-idempotent at the
domain level. Without an explicit dedup key the same retried POST
materialises as two distinct orders.

The pattern mirrors what Sales already does at the payment-gateway
boundary: clients send an ``Idempotency-Key`` header; Sales remembers
the response it returned for that key and replays it byte-for-byte on
subsequent calls.

Only terminal HTTP responses are stored (the same rule the
fake-payment-gateway README documents): 2xx and 4xx are deterministic
outcomes of the same business attempt; 5xx is transient by contract
and not cached, so retry can reach a different result.

Concurrency: the PK on ``key`` is the lock. Two parallel POSTs racing
with the same key are serialised by the database — one wins the
INSERT, the other gets an IntegrityError and replays the winner's
stored response. There is no application-level mutex.
"""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

import sqlalchemy as sa
from sqlmodel import Field, Session, SQLModel


class ClientRequestIdempotencyInvariantError(Exception):
    """Raised when a ClientRequestIdempotency row would be invalid."""


class ClientRequestIdempotency(SQLModel, table=True):
    """Stored terminal response for a given client-supplied key."""

    __tablename__ = "client_request_idempotency"

    key: str = Field(primary_key=True, max_length=255)
    response_status: int
    # JSON blob of the response body. Stored verbatim so replay is
    # byte-identical regardless of how the body was constructed.
    response_body: dict[str, Any] = Field(sa_column=sa.Column(sa.JSON, nullable=False))
    created_at: datetime = Field(default_factory=lambda: datetime.now(UTC))

    def __init__(self, **data: Any) -> None:
        key = data.get("key", "")
        if not (isinstance(key, str) and key.strip()):
            raise ClientRequestIdempotencyInvariantError("key must be non-empty")
        status = data.get("response_status")
        if status is None or not (100 <= int(status) <= 599):
            raise ClientRequestIdempotencyInvariantError(
                "response_status must be a valid HTTP status code"
            )
        body = data.get("response_body")
        if not isinstance(body, dict):
            raise ClientRequestIdempotencyInvariantError("response_body must be a dict")
        super().__init__(**data)


def load_idempotent_response(session: Session, key: str) -> ClientRequestIdempotency | None:
    """Return a previously-stored response for ``key``, or None."""
    return session.get(ClientRequestIdempotency, key)


def store_idempotent_response(
    session: Session, *, key: str, status: int, body: dict[str, Any]
) -> None:
    """Persist the terminal response for ``key``. Caller commits.

    The PK on ``key`` makes the insert race-free: a parallel request
    that already inserted produces an IntegrityError here, which the
    caller catches to replay the stored response instead.
    """
    session.add(
        ClientRequestIdempotency(
            key=key,
            response_status=status,
            response_body=body,
        )
    )
    session.flush()
