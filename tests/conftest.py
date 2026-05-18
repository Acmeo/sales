from __future__ import annotations

import json
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any

import fakeredis
import pytest
from pydantic import TypeAdapter
from sqlalchemy import event
from sqlalchemy.engine import Engine
from sqlalchemy.pool import StaticPool
from sqlmodel import Session, SQLModel, create_engine

# Import model modules so SQLModel.metadata is populated before create_all.
# Use the dotted form to avoid binding bare names that would collide with the
# entity fixtures defined later in this file.
import sales.inventory_reservation  # noqa: F401
import sales.order  # noqa: F401
import sales.outbox  # noqa: F401
import sales.payment_record  # noqa: F401
from sales.config import get_settings
from sales.inventory_reservation import InventoryReservation
from sales.order import Order, OrderItem
from sales.outbox import OutboxEvent
from sales.payment_record import PaymentRecord

_TESTS_DATA = Path(__file__).parent / "data"


def _load_base(name: str) -> dict[str, Any]:
    loaded: dict[str, Any] = json.loads((_TESTS_DATA / f"{name}.json").read_text())
    return loaded


def _build[E: SQLModel](cls: type[E], base: dict[str, Any], overrides: dict[str, Any]) -> E:
    """Shallow merge base ⊕ overrides, coerce field values, construct via cls.

    Each provided value is coerced against the field's declared annotation
    using a TypeAdapter (str → UUID, str → Decimal, str → datetime tz-aware,
    str → Enum). Then the standard SQLModel constructor is invoked so the
    SQLAlchemy mapped state is wired up correctly.

    The aggregate ``__init__`` invariants do run during construction. The
    JSON defaults in ``tests/data`` are valid by construction; tests of
    invariant violations build entities inline via ``EntityClass(...)`` and
    do not use these fixtures.
    """
    merged = {**base, **overrides}
    typed: dict[str, Any] = {}
    for name, field in cls.model_fields.items():
        if name not in merged:
            continue
        typed[name] = TypeAdapter(field.annotation).validate_python(merged[name])
    return cls(**typed)


@pytest.fixture
def sqlite_engine() -> Iterator[Engine]:
    engine = create_engine(
        "sqlite:///:memory:",
        connect_args={"check_same_thread": False},
        # StaticPool keeps a single shared connection, so SQLite's
        # connection-scoped :memory: database is visible across threads
        # (FastAPI's TestClient runs def endpoints in a threadpool).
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
    """Configure base URLs and short timeouts for HTTP client tests.

    Tests using respx to intercept requests need a base URL set in env
    so Settings() resolves. Timeouts are kept low so accidental real
    network calls fail fast.
    """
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


@pytest.fixture
def inventory_reservation_base() -> dict[str, Any]:
    return _load_base("inventory_reservation")


@pytest.fixture
def inventory_reservation_overrides(request: pytest.FixtureRequest) -> dict[str, Any]:
    return getattr(request, "param", {})


@pytest.fixture
def inventory_reservation(
    inventory_reservation_base: dict[str, Any],
    inventory_reservation_overrides: dict[str, Any],
) -> InventoryReservation:
    return _build(InventoryReservation, inventory_reservation_base, inventory_reservation_overrides)


@pytest.fixture
def order_base() -> dict[str, Any]:
    return _load_base("order")


@pytest.fixture
def order_overrides(request: pytest.FixtureRequest) -> dict[str, Any]:
    return getattr(request, "param", {})


@pytest.fixture
def order(order_base: dict[str, Any], order_overrides: dict[str, Any]) -> Order:
    return _build(Order, order_base, order_overrides)


@pytest.fixture
def order_item_base() -> dict[str, Any]:
    return _load_base("order_item")


@pytest.fixture
def order_item_overrides(request: pytest.FixtureRequest) -> dict[str, Any]:
    return getattr(request, "param", {})


@pytest.fixture
def order_item(order_item_base: dict[str, Any], order_item_overrides: dict[str, Any]) -> OrderItem:
    return _build(OrderItem, order_item_base, order_item_overrides)


@pytest.fixture
def outbox_event_base() -> dict[str, Any]:
    return _load_base("outbox_event")


@pytest.fixture
def outbox_event_overrides(request: pytest.FixtureRequest) -> dict[str, Any]:
    return getattr(request, "param", {})


@pytest.fixture
def outbox_event(
    outbox_event_base: dict[str, Any], outbox_event_overrides: dict[str, Any]
) -> OutboxEvent:
    return _build(OutboxEvent, outbox_event_base, outbox_event_overrides)


@pytest.fixture
def payment_record_base() -> dict[str, Any]:
    return _load_base("payment_record")


@pytest.fixture
def payment_record_overrides(request: pytest.FixtureRequest) -> dict[str, Any]:
    return getattr(request, "param", {})


@pytest.fixture
def payment_record(
    payment_record_base: dict[str, Any], payment_record_overrides: dict[str, Any]
) -> PaymentRecord:
    return _build(PaymentRecord, payment_record_base, payment_record_overrides)


@pytest.fixture
def populate_database(session: Session) -> Callable[..., None]:
    """Persist a sequence of entities and commit.

    Tests pass entities in the order required by foreign key constraints:
    parents before children. Each entity is flushed immediately so caller
    order is the order the database sees; passing children before parents
    surfaces as an IntegrityError at that point.

        populate_database(order, order_item, reservation)
    """

    def _populate(*entities: SQLModel) -> None:
        for entity in entities:
            session.add(entity)
            session.flush()
        session.commit()

    return _populate
