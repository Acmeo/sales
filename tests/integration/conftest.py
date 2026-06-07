from __future__ import annotations

import time
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any, cast

import httpx
import psycopg
import pytest
import redis
from testcontainers.compose import DockerCompose

_COMPOSE_DIR = Path(__file__).resolve().parent

# Host port mappings for the docker-compose stack (chosen high enough to
# avoid clashing with other local services that bind 5432/6379/8000/808x).
SALES_API_PORT = 28000
POSTGRES_PORT = 25432
REDIS_PORT = 26379

# WireMock admin URLs (mapped ports from docker-compose)
WIREMOCK_CATALOG = "http://localhost:28081"
WIREMOCK_IDENTITY = "http://localhost:28082"
WIREMOCK_PAYMENT = "http://localhost:28083"
WIREMOCK_SHIPPING = "http://localhost:28084"


@pytest.fixture(scope="session")
def compose() -> Iterator[DockerCompose]:
    # docker-compose.yml references images by tag (sales-*:latest). Pants
    # builds them ahead of the test via `runtime_package_dependencies` on
    # the python_tests target.
    with DockerCompose(
        str(_COMPOSE_DIR),
        compose_file_name="docker-compose.yml",
        pull=False,
        build=False,
    ) as c:
        # Wait for sales-api readiness. It depends on migrate, which depends
        # on postgres healthy. When ready, all four processes are up.
        _wait_for_http(f"http://localhost:{SALES_API_PORT}/v1/ready", timeout=180.0)
        yield c


def _wait_for_http(url: str, timeout: float = 30.0) -> None:
    deadline = time.time() + timeout
    last_error: str | None = None
    while time.time() < deadline:
        try:
            response = httpx.get(url, timeout=2.0)
            if response.status_code == 200:
                return
            last_error = f"status={response.status_code}"
        except httpx.RequestError as exc:
            last_error = str(exc)
        time.sleep(1.0)
    raise TimeoutError(f"{url} did not become ready within {timeout}s ({last_error})")


@pytest.fixture
def http_client(compose: DockerCompose) -> Iterator[httpx.Client]:
    with httpx.Client(base_url=f"http://localhost:{SALES_API_PORT}", timeout=10.0) as c:
        yield c


@pytest.fixture
def postgres_conn(compose: DockerCompose) -> Iterator[psycopg.Connection[Any]]:
    conn = psycopg.connect(f"postgresql://sales:sales@localhost:{POSTGRES_PORT}/sales")
    try:
        yield conn
    finally:
        conn.close()


@pytest.fixture
def redis_client(compose: DockerCompose) -> Iterator[redis.Redis]:
    client = redis.Redis(host="localhost", port=REDIS_PORT, db=0)
    try:
        yield client
    finally:
        client.close()


def _reset_wiremock(base_url: str) -> None:
    """Reset all stub mappings back to those loaded from disk."""
    httpx.post(f"{base_url}/__admin/mappings/reset", timeout=5.0)


def _stub_wiremock(base_url: str, mapping: dict[str, Any]) -> None:
    response = httpx.post(f"{base_url}/__admin/mappings", json=mapping, timeout=5.0)
    response.raise_for_status()


@pytest.fixture(autouse=True)
def clean_state(
    postgres_conn: psycopg.Connection[Any],
    redis_client: redis.Redis,
) -> Iterator[None]:
    """Reset all mutable state between tests.

    Postgres tables are TRUNCATEd (cascade for FKs). Redis is FLUSHALLed.
    WireMock mappings are reset to the files loaded at startup.
    """
    _truncate_all(postgres_conn)
    redis_client.flushall()
    for base in (WIREMOCK_CATALOG, WIREMOCK_IDENTITY, WIREMOCK_PAYMENT, WIREMOCK_SHIPPING):
        _reset_wiremock(base)
    yield


def _truncate_all(conn: psycopg.Connection[Any]) -> None:
    with conn.cursor() as cur:
        cur.execute(
            """
            TRUNCATE TABLE
                outbox_events,
                payment_records,
                inventory_reservations,
                order_items,
                orders
            RESTART IDENTITY CASCADE
            """
        )
    conn.commit()


# --- Polling helpers as fixtures-as-callable ---


@pytest.fixture
def wait_for_redis_event(
    redis_client: redis.Redis,
) -> Callable[..., dict[bytes, bytes]]:
    def _wait(*, stream: str, event_type: str, timeout: float = 15.0) -> dict[bytes, bytes]:
        deadline = time.time() + timeout
        while time.time() < deadline:
            # The redis-py type stubs return Awaitable|Any for xrange because
            # the same class supports sync and async; we use the sync client.
            entries = cast(
                list[tuple[bytes, dict[bytes, bytes]]],
                redis_client.xrange(stream, "-", "+"),
            )
            for _entry_id, fields in entries:
                if fields.get(b"event_type") == event_type.encode():
                    return fields
            time.sleep(0.2)
        raise TimeoutError(f"event_type={event_type} not seen on stream={stream} within {timeout}s")

    return _wait


@pytest.fixture
def wait_for_order_status(
    postgres_conn: psycopg.Connection[Any],
) -> Callable[..., str]:
    def _wait(*, order_id: str, expected: str, timeout: float = 15.0) -> str:
        deadline = time.time() + timeout
        last_seen: str | None = None
        while time.time() < deadline:
            with postgres_conn.cursor() as cur:
                cur.execute("SELECT status FROM orders WHERE id = %s", (order_id,))
                row = cur.fetchone()
            postgres_conn.commit()
            if row is not None:
                last_seen = str(row[0])
                if last_seen == expected:
                    return last_seen
            time.sleep(0.3)
        raise TimeoutError(
            f"order {order_id} did not reach status {expected} within {timeout}s; "
            f"last seen: {last_seen or 'absent'}"
        )

    return _wait


@pytest.fixture
def stub_payment_declined() -> Callable[..., None]:
    def _stub(*, reason: str = "insufficient_funds") -> None:
        _reset_wiremock(WIREMOCK_PAYMENT)
        _stub_wiremock(
            WIREMOCK_PAYMENT,
            {
                "request": {
                    "method": "POST",
                    "url": "/v1/authorizations",
                },
                "response": {
                    "status": 402,
                    "jsonBody": {"status": "declined", "reason": reason},
                },
            },
        )

    return _stub


@pytest.fixture
def stub_payment_unavailable() -> Callable[[], None]:
    def _stub() -> None:
        _reset_wiremock(WIREMOCK_PAYMENT)
        _stub_wiremock(
            WIREMOCK_PAYMENT,
            {
                "request": {
                    "method": "POST",
                    "url": "/v1/authorizations",
                },
                "response": {"status": 503},
            },
        )

    return _stub


@pytest.fixture
def restore_payment_happy() -> Callable[[], None]:
    """Restore the payment gateway to its default happy-path mapping."""

    def _restore() -> None:
        _reset_wiremock(WIREMOCK_PAYMENT)

    return _restore
