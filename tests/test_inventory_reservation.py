from datetime import UTC, datetime, timedelta
from uuid import uuid4

import pytest

from sales.models.inventory_reservation import (
    InventoryReservation,
    InventoryReservationInvariantError,
    InventoryReservationStateError,
    ReservationStatus,
)


def test_reservation_is_pending_and_timestamped_on_creation() -> None:
    before = datetime.now(UTC)
    reservation = InventoryReservation(
        order_id=uuid4(),
        product_id="sku-1",
        quantity=2,
        expires_at=before + timedelta(minutes=15),
    )
    after = datetime.now(UTC)

    assert reservation.status == ReservationStatus.PENDING
    assert reservation.confirmed_at is None
    assert reservation.released_at is None
    assert reservation.expired_at is None
    assert before <= reservation.created_at <= after


def test_reservation_rejects_empty_product_id() -> None:
    with pytest.raises(InventoryReservationInvariantError):
        InventoryReservation(
            order_id=uuid4(),
            product_id="   ",
            quantity=2,
            expires_at=datetime.now(UTC) + timedelta(minutes=15),
        )


def test_reservation_rejects_zero_quantity() -> None:
    with pytest.raises(InventoryReservationInvariantError):
        InventoryReservation(
            order_id=uuid4(),
            product_id="sku-1",
            quantity=0,
            expires_at=datetime.now(UTC) + timedelta(minutes=15),
        )


def test_reservation_rejects_negative_quantity() -> None:
    with pytest.raises(InventoryReservationInvariantError):
        InventoryReservation(
            order_id=uuid4(),
            product_id="sku-1",
            quantity=-1,
            expires_at=datetime.now(UTC) + timedelta(minutes=15),
        )


def test_reservation_rejects_expires_at_equal_to_created_at() -> None:
    now = datetime.now(UTC)
    with pytest.raises(InventoryReservationInvariantError):
        InventoryReservation(
            order_id=uuid4(),
            product_id="sku-1",
            quantity=2,
            created_at=now,
            expires_at=now,
        )


def test_reservation_rejects_expires_at_before_created_at() -> None:
    now = datetime.now(UTC)
    with pytest.raises(InventoryReservationInvariantError):
        InventoryReservation(
            order_id=uuid4(),
            product_id="sku-1",
            quantity=2,
            created_at=now,
            expires_at=now - timedelta(seconds=1),
        )


def test_reservation_accepts_expires_at_strictly_after_created_at() -> None:
    now = datetime.now(UTC)
    reservation = InventoryReservation(
        order_id=uuid4(),
        product_id="sku-1",
        quantity=2,
        created_at=now,
        expires_at=now + timedelta(minutes=15),
    )

    assert reservation.created_at == now
    assert reservation.expires_at == now + timedelta(minutes=15)


def test_confirm_pending_reservation_sets_status_and_timestamp() -> None:
    reservation = InventoryReservation(
        order_id=uuid4(),
        product_id="sku-1",
        quantity=2,
        expires_at=datetime.now(UTC) + timedelta(minutes=15),
    )
    before = datetime.now(UTC)
    reservation.confirm()
    after = datetime.now(UTC)

    assert reservation.status == ReservationStatus.CONFIRMED
    assert reservation.confirmed_at is not None
    assert before <= reservation.confirmed_at <= after


def test_confirm_confirmed_reservation_raises() -> None:
    reservation = InventoryReservation(
        order_id=uuid4(),
        product_id="sku-1",
        quantity=2,
        expires_at=datetime.now(UTC) + timedelta(minutes=15),
    )
    reservation.confirm()
    with pytest.raises(InventoryReservationStateError):
        reservation.confirm()


def test_confirm_released_reservation_raises() -> None:
    reservation = InventoryReservation(
        order_id=uuid4(),
        product_id="sku-1",
        quantity=2,
        expires_at=datetime.now(UTC) + timedelta(minutes=15),
    )
    reservation.release()
    with pytest.raises(InventoryReservationStateError):
        reservation.confirm()


def test_confirm_expired_reservation_raises() -> None:
    reservation = InventoryReservation(
        order_id=uuid4(),
        product_id="sku-1",
        quantity=2,
        expires_at=datetime.now(UTC) + timedelta(minutes=15),
    )
    reservation.expire()
    with pytest.raises(InventoryReservationStateError):
        reservation.confirm()


def test_release_pending_reservation_sets_status_and_timestamp() -> None:
    reservation = InventoryReservation(
        order_id=uuid4(),
        product_id="sku-1",
        quantity=2,
        expires_at=datetime.now(UTC) + timedelta(minutes=15),
    )
    before = datetime.now(UTC)
    reservation.release()
    after = datetime.now(UTC)

    assert reservation.status == ReservationStatus.RELEASED
    assert reservation.released_at is not None
    assert before <= reservation.released_at <= after


def test_release_confirmed_reservation_raises() -> None:
    reservation = InventoryReservation(
        order_id=uuid4(),
        product_id="sku-1",
        quantity=2,
        expires_at=datetime.now(UTC) + timedelta(minutes=15),
    )
    reservation.confirm()
    with pytest.raises(InventoryReservationStateError):
        reservation.release()


def test_release_released_reservation_raises() -> None:
    reservation = InventoryReservation(
        order_id=uuid4(),
        product_id="sku-1",
        quantity=2,
        expires_at=datetime.now(UTC) + timedelta(minutes=15),
    )
    reservation.release()
    with pytest.raises(InventoryReservationStateError):
        reservation.release()


def test_release_expired_reservation_raises() -> None:
    reservation = InventoryReservation(
        order_id=uuid4(),
        product_id="sku-1",
        quantity=2,
        expires_at=datetime.now(UTC) + timedelta(minutes=15),
    )
    reservation.expire()
    with pytest.raises(InventoryReservationStateError):
        reservation.release()


def test_expire_pending_reservation_sets_status_and_timestamp() -> None:
    reservation = InventoryReservation(
        order_id=uuid4(),
        product_id="sku-1",
        quantity=2,
        expires_at=datetime.now(UTC) + timedelta(minutes=15),
    )
    before = datetime.now(UTC)
    reservation.expire()
    after = datetime.now(UTC)

    assert reservation.status == ReservationStatus.EXPIRED
    assert reservation.expired_at is not None
    assert before <= reservation.expired_at <= after


def test_expire_confirmed_reservation_raises() -> None:
    reservation = InventoryReservation(
        order_id=uuid4(),
        product_id="sku-1",
        quantity=2,
        expires_at=datetime.now(UTC) + timedelta(minutes=15),
    )
    reservation.confirm()
    with pytest.raises(InventoryReservationStateError):
        reservation.expire()


def test_expire_released_reservation_raises() -> None:
    reservation = InventoryReservation(
        order_id=uuid4(),
        product_id="sku-1",
        quantity=2,
        expires_at=datetime.now(UTC) + timedelta(minutes=15),
    )
    reservation.release()
    with pytest.raises(InventoryReservationStateError):
        reservation.expire()


def test_expire_expired_reservation_raises() -> None:
    reservation = InventoryReservation(
        order_id=uuid4(),
        product_id="sku-1",
        quantity=2,
        expires_at=datetime.now(UTC) + timedelta(minutes=15),
    )
    reservation.expire()
    with pytest.raises(InventoryReservationStateError):
        reservation.expire()
