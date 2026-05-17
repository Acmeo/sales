from __future__ import annotations

from collections.abc import Iterator

import pytest
from sqlalchemy.engine import Engine
from sqlmodel import Session, SQLModel, create_engine

# Import all model modules so SQLModel.metadata is populated before create_all.
from sales import inventory_reservation, order, outbox, payment_record  # noqa: F401
from sales.config import get_settings


@pytest.fixture
def sqlite_engine() -> Iterator[Engine]:
    engine = create_engine(
        "sqlite:///:memory:",
        connect_args={"check_same_thread": False},
    )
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
    get_settings.cache_clear()
    yield
    get_settings.cache_clear()
