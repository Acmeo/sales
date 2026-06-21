from __future__ import annotations

import json
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any

import fakeredis
import pytest
import respx
from httpx import Response
from pydantic import TypeAdapter
from sqlalchemy import event
from sqlalchemy.engine import Engine
from sqlalchemy.pool import StaticPool
from sqlmodel import Session, SQLModel, create_engine

# Import model modules so SQLModel.metadata is populated before create_all.
import sales.models.client_request_idempotency  # noqa: F401
import sales.models.inventory_reservation  # noqa: F401
import sales.models.order  # noqa: F401
import sales.models.outbox  # noqa: F401
import sales.models.payment_record  # noqa: F401
import sales.models.stock_position  # noqa: F401
from sales.config import get_settings
from sales.models import InventoryReservation, Order, OrderItem, OutboxEvent, PaymentRecord

_TESTS_DATA = Path(__file__).parent / "data"


# --- Engine, session, settings ---


@pytest.fixture
def sqlite_engine() -> Iterator[Engine]:
    engine = create_engine(
        "sqlite:///:memory:",
        connect_args={"check_same_thread": False},
        # StaticPool keeps a single shared connection so SQLite's
        # connection-scoped :memory: database is visible across threads.
        poolclass=StaticPool,
    )

    @event.listens_for(engine, "connect")
    def _enable_sqlite_foreign_keys(dbapi_connection: Any, _: Any) -> None:
        cursor = dbapi_connection.cursor()
        cursor.execute("PRAGMA foreign_keys=ON")
        cursor.close()

    SQLModel.metadata.create_all(engine)
    try:
        yield engine
    finally:
        engine.dispose()


@pytest.fixture
def session(sqlite_engine: Engine) -> Iterator[Session]:
    with Session(sqlite_engine) as s:
        yield s


@pytest.fixture
def http_client_settings(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    monkeypatch.setenv("SALES_DATABASE_URL", "sqlite:///:memory:")
    monkeypatch.setenv("SALES_CATALOG_BASE_URL", "http://catalog.test")
    monkeypatch.setenv("SALES_CATALOG_TIMEOUT_SECONDS", "1.0")
    monkeypatch.setenv("SALES_IDENTITY_BASE_URL", "http://identity.test")
    monkeypatch.setenv("SALES_IDENTITY_TIMEOUT_SECONDS", "1.0")
    monkeypatch.setenv("SALES_PAYMENT_GATEWAY_BASE_URL", "http://payments.test")
    monkeypatch.setenv("SALES_PAYMENT_GATEWAY_TIMEOUT_SECONDS", "1.0")
    monkeypatch.setenv("SALES_SHIPPING_CARRIER_BASE_URL", "http://shipping.test")
    monkeypatch.setenv("SALES_SHIPPING_CARRIER_TIMEOUT_SECONDS", "1.0")
    monkeypatch.setenv("SALES_REDIS_URL", "redis://localhost:6379/0")
    monkeypatch.setenv("SALES_OUTBOX_STREAM_PREFIX", "sales-test")
    get_settings.cache_clear()
    yield
    get_settings.cache_clear()


@pytest.fixture
def redis_client() -> Iterator[fakeredis.FakeRedis]:
    client = fakeredis.FakeRedis(decode_responses=False)
    try:
        yield client
    finally:
        client.flushall()
        client.close()


# --- Entity fixtures: base list from JSON, overrides list, merged-by-PK ---


def load_base(name: str) -> list[dict[str, Any]]:
    loaded: list[dict[str, Any]] = json.loads((_TESTS_DATA / f"{name}.json").read_text())
    return loaded


def merge_by_pk(
    base: list[dict[str, Any]],
    overrides: list[dict[str, Any]],
    pk_field: str = "id",
) -> list[dict[str, Any]]:
    """Merge overrides into base by primary key.

    Rows in overrides whose PK matches a row in base merge field-by-field
    into that base row (override fields win). Rows in overrides whose PK
    is not in base are appended as new rows. Order is preserved: base
    rows come first (in their original order), then unmatched overrides
    (in their order of appearance).
    """
    by_pk: dict[Any, dict[str, Any]] = {row[pk_field]: dict(row) for row in base}
    order: list[Any] = [row[pk_field] for row in base]
    for override in overrides:
        pk = override[pk_field]
        if pk in by_pk:
            by_pk[pk] = {**by_pk[pk], **override}
        else:
            by_pk[pk] = dict(override)
            order.append(pk)
    return [by_pk[pk] for pk in order]


def build_entity[E: SQLModel](cls: type[E], row: dict[str, Any]) -> E:
    """Construct a model instance, coercing each value to its annotated type.

    The model ``__init__`` invariants run during construction.
    """
    typed: dict[str, Any] = {}
    for name, field in cls.model_fields.items():
        if name not in row:
            continue
        typed[name] = TypeAdapter(field.annotation).validate_python(row[name])
    return cls(**typed)


@pytest.fixture
def order_base() -> list[dict[str, Any]]:
    return load_base("order")


@pytest.fixture
def order_overrides(request: pytest.FixtureRequest) -> list[dict[str, Any]]:
    return getattr(request, "param", [])


@pytest.fixture
def orders(
    order_base: list[dict[str, Any]], order_overrides: list[dict[str, Any]]
) -> list[dict[str, Any]]:
    return merge_by_pk(order_base, order_overrides)


@pytest.fixture
def order_item_base() -> list[dict[str, Any]]:
    return load_base("order_item")


@pytest.fixture
def order_item_overrides(request: pytest.FixtureRequest) -> list[dict[str, Any]]:
    return getattr(request, "param", [])


@pytest.fixture
def order_items(
    order_item_base: list[dict[str, Any]],
    order_item_overrides: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    return merge_by_pk(order_item_base, order_item_overrides)


@pytest.fixture
def inventory_reservation_base() -> list[dict[str, Any]]:
    return load_base("inventory_reservation")


@pytest.fixture
def inventory_reservation_overrides(
    request: pytest.FixtureRequest,
) -> list[dict[str, Any]]:
    return getattr(request, "param", [])


@pytest.fixture
def inventory_reservations(
    inventory_reservation_base: list[dict[str, Any]],
    inventory_reservation_overrides: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    return merge_by_pk(inventory_reservation_base, inventory_reservation_overrides)


@pytest.fixture
def payment_record_base() -> list[dict[str, Any]]:
    return load_base("payment_record")


@pytest.fixture
def payment_record_overrides(
    request: pytest.FixtureRequest,
) -> list[dict[str, Any]]:
    return getattr(request, "param", [])


@pytest.fixture
def payment_records(
    payment_record_base: list[dict[str, Any]],
    payment_record_overrides: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    return merge_by_pk(payment_record_base, payment_record_overrides)


@pytest.fixture
def outbox_event_base() -> list[dict[str, Any]]:
    return load_base("outbox_event")


@pytest.fixture
def outbox_event_overrides(
    request: pytest.FixtureRequest,
) -> list[dict[str, Any]]:
    return getattr(request, "param", [])


@pytest.fixture
def outbox_events(
    outbox_event_base: list[dict[str, Any]],
    outbox_event_overrides: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    return merge_by_pk(outbox_event_base, outbox_event_overrides)


# --- Autouse populate_database ---


@pytest.fixture(autouse=True)
def populate_database(
    session: Session,
    orders: list[dict[str, Any]],
    order_items: list[dict[str, Any]],
    inventory_reservations: list[dict[str, Any]],
    payment_records: list[dict[str, Any]],
    outbox_events: list[dict[str, Any]],
) -> None:
    """Persist the merged-by-PK rows for every table in FK order, then commit.

    Tests that want an empty DB redefine this fixture as a no-op in their
    own file.
    """
    for row in orders:
        session.add(build_entity(Order, row))
    session.flush()
    for row in order_items:
        session.add(build_entity(OrderItem, row))
    for row in inventory_reservations:
        session.add(build_entity(InventoryReservation, row))
    for row in payment_records:
        session.add(build_entity(PaymentRecord, row))
    for row in outbox_events:
        session.add(build_entity(OutboxEvent, row))
    session.commit()


# --- HTTP mount fixtures ---


@pytest.fixture
def respx_router() -> Iterator[respx.MockRouter]:
    with respx.mock(assert_all_called=False) as router:
        yield router


# Identity


@pytest.fixture
def mount_identity_success(
    respx_router: respx.MockRouter,
) -> Callable[..., None]:
    def _mount(*, customer_id: str, country_code: str = "ES") -> None:
        respx_router.post("http://identity.test/v1/sessions/validate").mock(
            return_value=Response(
                200,
                json={
                    "customer_id": customer_id,
                    "email": "user@example.com",
                    "country_code": country_code,
                },
            )
        )

    return _mount


@pytest.fixture
def mount_identity_invalid_session(
    respx_router: respx.MockRouter,
) -> Callable[[], None]:
    def _mount() -> None:
        respx_router.post("http://identity.test/v1/sessions/validate").mock(
            return_value=Response(401, json={"error": "invalid_session"})
        )

    return _mount


@pytest.fixture
def mount_identity_unavailable(
    respx_router: respx.MockRouter,
) -> Callable[[], None]:
    def _mount() -> None:
        respx_router.post("http://identity.test/v1/sessions/validate").mock(
            return_value=Response(503)
        )

    return _mount


# Catalog prices


@pytest.fixture
def mount_catalog_prices_success(
    respx_router: respx.MockRouter,
) -> Callable[..., None]:
    def _mount(*, items: list[tuple[str, str, str, str]]) -> None:
        # items: list of (product_id, product_name, amount, currency)
        respx_router.get("http://catalog.test/v1/prices").mock(
            return_value=Response(
                200,
                json={
                    "prices": [
                        {
                            "product_id": pid,
                            "product_name": name,
                            "amount": amount,
                            "currency": currency,
                        }
                        for pid, name, amount, currency in items
                    ]
                },
            )
        )

    return _mount


@pytest.fixture
def mount_catalog_prices_unavailable(
    respx_router: respx.MockRouter,
) -> Callable[[], None]:
    def _mount() -> None:
        respx_router.get("http://catalog.test/v1/prices").mock(return_value=Response(503))

    return _mount


# Catalog availability


@pytest.fixture
def mount_catalog_availability_success(
    respx_router: respx.MockRouter,
    session: Session,
) -> Callable[..., None]:
    def _mount(*, items: list[tuple[str, int]]) -> None:
        # items: list of (product_id, available_count)
        respx_router.get("http://catalog.test/v1/availability").mock(
            return_value=Response(
                200,
                json={
                    "availability": [
                        {"product_id": pid, "available": avail} for pid, avail in items
                    ]
                },
            )
        )
        # Mirror catalog's `available` into the Sales-internal stock
        # counter so place_order's transactional decrement finds a row.
        # In production these are kept aligned by a sync mechanism
        # outside Sales; in tests we seed them together because the
        # mocked catalog response and the Sales seed represent the same
        # underlying fact (a product with N units).
        from sales.models import SalesStockPosition

        for pid, avail in items:
            row = session.get(SalesStockPosition, pid)
            if row is None:
                session.add(SalesStockPosition(product_id=pid, available=avail))
            else:
                row.available = avail
        session.commit()

    return _mount


@pytest.fixture
def mount_catalog_availability_unavailable(
    respx_router: respx.MockRouter,
) -> Callable[[], None]:
    def _mount() -> None:
        respx_router.get("http://catalog.test/v1/availability").mock(return_value=Response(503))

    return _mount


# Payment gateway


@pytest.fixture
def mount_payment_success(
    respx_router: respx.MockRouter,
) -> Callable[..., None]:
    def _mount(*, reference: str = "gw_ref_default") -> None:
        respx_router.post("http://payments.test/v1/authorizations").mock(
            return_value=Response(
                200,
                json={
                    "authorization_id": "auth-abc",
                    "status": "authorized",
                    "reference": reference,
                },
            )
        )

    return _mount


@pytest.fixture
def mount_payment_declined(
    respx_router: respx.MockRouter,
) -> Callable[..., None]:
    def _mount(*, reason: str = "insufficient_funds") -> None:
        respx_router.post("http://payments.test/v1/authorizations").mock(
            return_value=Response(402, json={"status": "declined", "reason": reason})
        )

    return _mount


@pytest.fixture
def mount_payment_unavailable(
    respx_router: respx.MockRouter,
) -> Callable[[], None]:
    def _mount() -> None:
        respx_router.post("http://payments.test/v1/authorizations").mock(return_value=Response(503))

    return _mount


@pytest.fixture
def mount_payment_protocol_error(
    respx_router: respx.MockRouter,
) -> Callable[[], None]:
    def _mount() -> None:
        respx_router.post("http://payments.test/v1/authorizations").mock(
            return_value=Response(200, json={})
        )

    return _mount


# Shipping carrier


@pytest.fixture
def mount_shipping_success(
    respx_router: respx.MockRouter,
) -> Callable[..., None]:
    def _mount(
        *,
        tracking: str = "TRK-default",
        reference: str = "carrier-ref-default",
        eta: str = "2026-05-25T10:00:00+00:00",
    ) -> None:
        respx_router.post("http://shipping.test/v1/shipments").mock(
            return_value=Response(
                200,
                json={
                    "tracking_number": tracking,
                    "carrier_reference": reference,
                    "estimated_delivery_at": eta,
                },
            )
        )

    return _mount


@pytest.fixture
def mount_shipping_unavailable(
    respx_router: respx.MockRouter,
) -> Callable[[], None]:
    def _mount() -> None:
        respx_router.post("http://shipping.test/v1/shipments").mock(return_value=Response(503))

    return _mount
