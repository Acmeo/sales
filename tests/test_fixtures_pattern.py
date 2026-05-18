from __future__ import annotations

from decimal import Decimal
from typing import Any
from uuid import UUID

import pytest
from sqlmodel import Session, select

from sales.models.order import Order, OrderStatus

_TEST_ORDER_ID = "00000000-0000-0000-0000-000000000a01"
_OTHER_ORDER_ID = "00000000-0000-0000-0000-000000000a02"


# Override populate_database to a no-op so these tests exercise the
# fixture pattern without auto-persisting rows. Tests that want DB
# population call it explicitly via the inline helper below.


@pytest.fixture(autouse=True)
def populate_database() -> None:
    return None


# Override order_base so merge-by-PK tests have a baseline row to merge with.


@pytest.fixture
def order_base() -> list[dict[str, Any]]:
    return [
        {
            "id": _TEST_ORDER_ID,
            "customer_id": "cust-fixture",
            "status": "PENDING",
            "subtotal": "100.00",
            "tax": "21.00",
            "total": "121.00",
            "created_at": "2026-05-17T10:00:00+00:00",
        }
    ]


# --- bases come from JSON as lists ---


def test_order_item_base_loads_from_json_as_list(
    order_item_base: list[dict[str, Any]],
) -> None:
    assert isinstance(order_item_base, list)
    assert order_item_base == []


def test_inventory_reservation_base_loads_from_json_as_list(
    inventory_reservation_base: list[dict[str, Any]],
) -> None:
    assert isinstance(inventory_reservation_base, list)
    assert inventory_reservation_base == []


def test_payment_record_base_loads_from_json_as_list(
    payment_record_base: list[dict[str, Any]],
) -> None:
    assert isinstance(payment_record_base, list)
    assert payment_record_base == []


def test_outbox_event_base_loads_from_json_as_list(
    outbox_event_base: list[dict[str, Any]],
) -> None:
    assert isinstance(outbox_event_base, list)
    assert outbox_event_base == []


# --- overrides default to empty list ---


def test_order_overrides_default_is_empty_list(
    order_overrides: list[dict[str, Any]],
) -> None:
    assert order_overrides == []


def test_payment_record_overrides_default_is_empty_list(
    payment_record_overrides: list[dict[str, Any]],
) -> None:
    assert payment_record_overrides == []


def test_outbox_event_overrides_default_is_empty_list(
    outbox_event_overrides: list[dict[str, Any]],
) -> None:
    assert outbox_event_overrides == []


# --- merge-by-PK behavior ---


def test_merged_orders_with_no_overrides_equals_base(
    orders: list[dict[str, Any]], order_base: list[dict[str, Any]]
) -> None:
    assert orders == order_base


@pytest.mark.parametrize(
    "order_overrides",
    [
        [
            {
                "id": _OTHER_ORDER_ID,
                "customer_id": "cust-new",
                "status": "PENDING",
                "subtotal": "10.00",
                "tax": "0.00",
                "total": "10.00",
                "created_at": "2026-05-17T11:00:00+00:00",
            }
        ]
    ],
    indirect=True,
)
def test_merge_overrides_with_new_pk_appends_row(
    orders: list[dict[str, Any]],
) -> None:
    assert len(orders) == 2
    pks = [row["id"] for row in orders]
    assert pks == [_TEST_ORDER_ID, _OTHER_ORDER_ID]


@pytest.mark.parametrize(
    "order_overrides",
    [[{"id": _TEST_ORDER_ID, "subtotal": "200.00", "total": "242.00"}]],
    indirect=True,
)
def test_merge_overrides_with_existing_pk_merges_field_by_field(
    orders: list[dict[str, Any]],
) -> None:
    assert len(orders) == 1
    row = orders[0]
    assert row["id"] == _TEST_ORDER_ID
    assert row["subtotal"] == "200.00"  # overridden
    assert row["total"] == "242.00"  # overridden
    assert row["customer_id"] == "cust-fixture"  # untouched
    assert row["tax"] == "21.00"  # untouched


# --- populate_database wiring ---


def test_no_op_populate_database_leaves_db_empty(session: Session) -> None:
    """With the file-level override above, no rows are persisted automatically."""
    assert list(session.exec(select(Order))) == []


def test_explicit_populate_inserts_orders_from_merged_list(
    session: Session,
    orders: list[dict[str, Any]],
) -> None:
    """Mirror what the autouse populate_database would do for the orders fixture."""
    from pydantic import TypeAdapter

    for row in orders:
        typed: dict[str, Any] = {}
        for name, field in Order.model_fields.items():
            if name in row:
                typed[name] = TypeAdapter(field.annotation).validate_python(row[name])
        session.add(Order(**typed))
    session.commit()

    db_orders = list(session.exec(select(Order)))
    assert len(db_orders) == 1
    persisted = db_orders[0]
    assert persisted.id == UUID(_TEST_ORDER_ID)
    assert persisted.status == OrderStatus.PENDING
    assert persisted.subtotal == Decimal("100.00")
    assert persisted.total == Decimal("121.00")


# --- referential identity across fixtures ---


@pytest.mark.parametrize(
    "order_item_overrides",
    [
        [
            {
                "id": "00000000-0000-0000-0000-000000000b01",
                "order_id": _TEST_ORDER_ID,
                "product_id": "prod-1",
                "product_name": "Widget",
                "quantity": 2,
                "unit_price": "50.00",
            }
        ]
    ],
    indirect=True,
)
def test_order_and_order_item_share_order_id(
    orders: list[dict[str, Any]],
    order_items: list[dict[str, Any]],
) -> None:
    assert len(orders) == 1
    assert len(order_items) == 1
    assert order_items[0]["order_id"] == orders[0]["id"]


@pytest.mark.parametrize(
    "payment_record_overrides",
    [
        [
            {
                "id": "00000000-0000-0000-0000-000000000c01",
                "order_id": _TEST_ORDER_ID,
                "amount": "121.00",
                "currency": "EUR",
                "payment_method_token": "pm-tok",
                "status": "PENDING",
                "created_at": "2026-05-17T10:00:00+00:00",
            }
        ]
    ],
    indirect=True,
)
def test_payment_record_does_not_require_order_in_db(
    payment_records: list[dict[str, Any]],
) -> None:
    # The payment_records fixture is independent of the orders fixture; the
    # FK is honored only when autouse populate_database actually inserts.
    assert len(payment_records) == 1
    assert payment_records[0]["order_id"] == _TEST_ORDER_ID
