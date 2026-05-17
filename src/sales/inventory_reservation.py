"""InventoryReservation aggregate for the Sales totality.

Represents the temporary hold on stock items associated with an Order
while the Order is in PENDING. A reservation starts in PENDING and
transitions to CONFIRMED when the Order is confirmed, to RELEASED if
the Order is cancelled before confirmation, or to EXPIRED when its TTL
elapses without confirmation. ``confirm``/``release``/``expire`` enforce
state-transition invariants on the live row; construction invariants
(non-empty product_id, strictly positive quantity, expires_at after
created_at) are enforced in ``__init__`` because SQLModel ``table=True``
classes bypass pydantic's validation chain.
"""

from datetime import UTC, datetime
from enum import Enum
from typing import Any
from uuid import UUID, uuid4

from sqlmodel import Field, Session, SQLModel, select


class ReservationStatus(str, Enum):
    PENDING = "PENDING"
    CONFIRMED = "CONFIRMED"
    RELEASED = "RELEASED"
    EXPIRED = "EXPIRED"


class InventoryReservationStateError(Exception):
    """Raised when an InventoryReservation is asked to transition from an invalid state."""


class InventoryReservationInvariantError(Exception):
    """Raised when InventoryReservation construction violates an invariant."""


class InventoryReservation(SQLModel, table=True):
    __tablename__ = "inventory_reservations"

    id: UUID = Field(default_factory=uuid4, primary_key=True)
    order_id: UUID = Field(foreign_key="orders.id", index=True)
    product_id: str = Field(index=True)
    quantity: int
    status: ReservationStatus = Field(default=ReservationStatus.PENDING)
    created_at: datetime = Field(default_factory=lambda: datetime.now(UTC))
    expires_at: datetime
    confirmed_at: datetime | None = None
    released_at: datetime | None = None
    expired_at: datetime | None = None

    def __init__(self, **data: Any) -> None:
        product_id = data.get("product_id", "")
        if not (isinstance(product_id, str) and product_id.strip()):
            raise InventoryReservationInvariantError("product_id must be non-empty")
        quantity = data.get("quantity")
        if quantity is not None and quantity <= 0:
            raise InventoryReservationInvariantError("quantity must be strictly positive")
        expires_at = data.get("expires_at")
        created_at = data.get("created_at") or datetime.now(UTC)
        if expires_at is not None and expires_at <= created_at:
            raise InventoryReservationInvariantError("expires_at must be strictly after created_at")
        super().__init__(**data)

    def confirm(self) -> None:
        if self.status != ReservationStatus.PENDING:
            raise InventoryReservationStateError(
                f"Cannot confirm reservation in status {self.status.value}"
            )
        self.status = ReservationStatus.CONFIRMED
        self.confirmed_at = datetime.now(UTC)

    def release(self) -> None:
        if self.status != ReservationStatus.PENDING:
            raise InventoryReservationStateError(
                f"Cannot release reservation in status {self.status.value}"
            )
        self.status = ReservationStatus.RELEASED
        self.released_at = datetime.now(UTC)

    def expire(self) -> None:
        if self.status != ReservationStatus.PENDING:
            raise InventoryReservationStateError(
                f"Cannot expire reservation in status {self.status.value}"
            )
        self.status = ReservationStatus.EXPIRED
        self.expired_at = datetime.now(UTC)


def save_reservation(session: Session, reservation: InventoryReservation) -> None:
    """Persist a new or modified reservation. Caller is responsible for commit."""
    session.add(reservation)
    session.flush()


def load_reservation_by_id(session: Session, reservation_id: UUID) -> InventoryReservation | None:
    return session.get(InventoryReservation, reservation_id)


def load_reservations_for_order(session: Session, order_id: UUID) -> list[InventoryReservation]:
    stmt = select(InventoryReservation).where(InventoryReservation.order_id == order_id)
    return list(session.exec(stmt))
