"""End-to-end integration tests for the Sales totality.

These tests exercise the four Sales processes (sales-api,
payment-handler, outbox-relay, shipping-dispatcher) running together
against real Postgres and real Redis, with WireMock standing in for
the external totalities (Catalog, Identity, payment gateway,
shipping carrier).

Each test issues HTTP requests to sales-api from the host and
verifies the resulting state by querying Postgres and reading the
Redis Streams that outbox-relay publishes to.
"""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

import httpx
import psycopg
import pytest

pytestmark = pytest.mark.integration

VALID_PRODUCT_ID = "prod-001"
VALID_TOKEN = "session-token-integration"
VALID_PAYMENT_METHOD = "pm-integration"


def _post_order(http_client: httpx.Client, *, quantity: int = 2) -> httpx.Response:
    return http_client.post(
        "/v1/orders",
        headers={"Authorization": f"Bearer {VALID_TOKEN}"},
        json={
            "items": [{"product_id": VALID_PRODUCT_ID, "quantity": quantity}],
            "payment_method_token": VALID_PAYMENT_METHOD,
        },
    )


def test_happy_path_order_reaches_confirmed_and_shipped(
    http_client: httpx.Client,
    postgres_conn: psycopg.Connection[Any],
    wait_for_redis_event: Callable[..., dict[bytes, bytes]],
    wait_for_order_status: Callable[..., str],
) -> None:
    # sales-api confirms the order synchronously and persists the payment as
    # AUTHORIZED. outbox-relay drains OrderConfirmed to Redis.
    # shipping-dispatcher then arranges shipping and emits ShippingArranged.
    response = _post_order(http_client)

    assert response.status_code == 201
    body = response.json()
    order_id = body["order_id"]
    assert body["status"] == "CONFIRMED"

    confirmed = wait_for_redis_event(stream="sales.order", event_type="OrderConfirmed")
    assert confirmed[b"entity_id"].decode() == order_id

    wait_for_order_status(order_id=order_id, expected="CONFIRMED")
    shipped = wait_for_redis_event(stream="sales.order", event_type="ShippingArranged")
    assert shipped[b"entity_id"].decode() == order_id

    with postgres_conn.cursor() as cur:
        cur.execute(
            "SELECT status, shipping_tracking_number FROM orders WHERE id = %s",
            (order_id,),
        )
        row = cur.fetchone()
    postgres_conn.commit()
    assert row is not None
    assert row[0] == "CONFIRMED"
    assert row[1] is not None


def test_payment_declined_cancels_order(
    http_client: httpx.Client,
    postgres_conn: psycopg.Connection[Any],
    stub_payment_declined: Callable[..., None],
    wait_for_redis_event: Callable[..., dict[bytes, bytes]],
) -> None:
    stub_payment_declined(reason="insufficient_funds")

    response = _post_order(http_client)

    assert response.status_code == 402
    body = response.json()
    order_id = body["order_id"]
    assert body["status"] == "cancelled"

    cancelled = wait_for_redis_event(stream="sales.order", event_type="OrderCancelled")
    assert cancelled[b"entity_id"].decode() == order_id

    with postgres_conn.cursor() as cur:
        cur.execute("SELECT status FROM orders WHERE id = %s", (order_id,))
        row = cur.fetchone()
    postgres_conn.commit()
    assert row is not None
    assert row[0] == "CANCELLED"


def test_gateway_unavailable_leaves_pending_then_handler_recovers(
    http_client: httpx.Client,
    postgres_conn: psycopg.Connection[Any],
    stub_payment_unavailable: Callable[[], None],
    restore_payment_happy: Callable[[], None],
    wait_for_redis_event: Callable[..., dict[bytes, bytes]],
    wait_for_order_status: Callable[..., str],
) -> None:
    # sales-api commits PENDING and propagates the gateway error.
    stub_payment_unavailable()

    response = _post_order(http_client)

    assert response.status_code == 503
    body = response.json()
    order_id = body["order_id"]
    assert body["status"] == "pending"

    with postgres_conn.cursor() as cur:
        cur.execute("SELECT status FROM orders WHERE id = %s", (order_id,))
        row = cur.fetchone()
    postgres_conn.commit()
    assert row is not None
    assert row[0] == "PENDING"

    # Restore the gateway and let payment-handler recover.
    restore_payment_happy()

    wait_for_order_status(order_id=order_id, expected="CONFIRMED", timeout=20.0)
    wait_for_redis_event(stream="sales.order", event_type="OrderConfirmed", timeout=20.0)


def test_get_order_returns_persisted_state_after_happy_path(
    http_client: httpx.Client,
    wait_for_redis_event: Callable[..., dict[bytes, bytes]],
) -> None:
    response = _post_order(http_client)
    assert response.status_code == 201
    order_id = response.json()["order_id"]

    # Wait for OrderConfirmed to be sure the workers ran.
    wait_for_redis_event(stream="sales.order", event_type="OrderConfirmed")

    response = http_client.get(f"/v1/orders/{order_id}")
    assert response.status_code == 200
    body = response.json()
    assert body["order_id"] == order_id
    assert body["status"] == "CONFIRMED"
    # 50.00 * 2 = 100.00 subtotal + 21% ES IVA = 121.00 total.
    assert body["total"] == "121.00"
