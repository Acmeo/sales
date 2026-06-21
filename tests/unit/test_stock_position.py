"""Tests for the Sales-internal stock counter.

Validates the conditional UPDATE semantics place_order relies on:
decrement when stock is available, fail without touching the row when
it is not. The headline concurrency property -- two place_orders
racing for the last unit must serialise to a single winner -- is
exercised in the integration suite against Postgres. SQLite under
StaticPool (single shared connection) cannot model the cross-thread
isolation needed for a meaningful concurrency assertion in unit tests.
"""

from __future__ import annotations

import pytest
from sqlmodel import Session

from sales.models import (
    SalesStockPosition,
    StockPositionInvariantError,
    get_available,
    release_stock,
    try_reserve_stock,
)


def _seed(session: Session, *, product_id: str, available: int) -> None:
    session.add(SalesStockPosition(product_id=product_id, available=available))
    session.commit()


def test_construction_rejects_empty_product_id() -> None:
    with pytest.raises(StockPositionInvariantError):
        SalesStockPosition(product_id="", available=10)


def test_construction_rejects_negative_available() -> None:
    with pytest.raises(StockPositionInvariantError):
        SalesStockPosition(product_id="p", available=-1)


def test_try_reserve_happy_path_decrements(session: Session) -> None:
    _seed(session, product_id="p", available=10)
    assert try_reserve_stock(session, product_id="p", quantity=3) is True
    session.commit()
    assert get_available(session, "p") == 7


def test_try_reserve_below_available_returns_false_and_keeps_row(
    session: Session,
) -> None:
    _seed(session, product_id="p", available=2)
    assert try_reserve_stock(session, product_id="p", quantity=5) is False
    session.commit()
    assert get_available(session, "p") == 2


def test_try_reserve_missing_row_returns_false(session: Session) -> None:
    # No seed: row does not exist.
    assert try_reserve_stock(session, product_id="ghost", quantity=1) is False
    session.commit()


def test_try_reserve_rejects_non_positive_quantity(session: Session) -> None:
    _seed(session, product_id="p", available=10)
    with pytest.raises(StockPositionInvariantError):
        try_reserve_stock(session, product_id="p", quantity=0)
    with pytest.raises(StockPositionInvariantError):
        try_reserve_stock(session, product_id="p", quantity=-1)


def test_release_increments(session: Session) -> None:
    _seed(session, product_id="p", available=4)
    release_stock(session, product_id="p", quantity=3)
    session.commit()
    assert get_available(session, "p") == 7


def test_reserve_then_release_round_trips(session: Session) -> None:
    _seed(session, product_id="p", available=5)
    assert try_reserve_stock(session, product_id="p", quantity=2) is True
    release_stock(session, product_id="p", quantity=2)
    session.commit()
    assert get_available(session, "p") == 5


def test_serial_reserves_drain_to_zero_and_extra_attempt_fails(
    session: Session,
) -> None:
    """Sequential exhaust test: the conditional UPDATE refuses to take
    the row below zero. This is the same predicate that, under a real
    connection pool, makes concurrent callers serialise to a single
    winner -- the integration suite asserts that property against
    Postgres.
    """
    session.add(SalesStockPosition(product_id="last-one", available=2))
    session.commit()

    assert try_reserve_stock(session, product_id="last-one", quantity=1) is True
    session.commit()
    assert try_reserve_stock(session, product_id="last-one", quantity=1) is True
    session.commit()
    # Stock now at 0; a third attempt must fail and leave the row
    # untouched.
    assert try_reserve_stock(session, product_id="last-one", quantity=1) is False
    session.commit()
    assert get_available(session, "last-one") == 0
