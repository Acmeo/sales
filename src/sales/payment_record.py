"""PaymentRecord aggregate for the Sales totality.

Represents the record of a payment attempt against the external Payment
Gateway for a given Order. A record starts in PENDING when the charge
is requested and moves to AUTHORIZED on a successful gateway response,
to FAILED on a rejected one, or to REFUNDED when a previously
AUTHORIZED charge is reversed. ``authorize``/``fail``/``refund`` enforce
state-transition invariants; construction invariants (strictly positive
amount, 3-letter uppercase ISO 4217 currency) are enforced in
``__init__`` because SQLModel ``table=True`` classes bypass pydantic's
validation chain.
"""

from datetime import UTC, datetime
from decimal import Decimal
from enum import Enum
from typing import Any
from uuid import UUID, uuid4

from sqlmodel import Field, Session, SQLModel, select


class PaymentStatus(str, Enum):
    PENDING = "PENDING"
    AUTHORIZED = "AUTHORIZED"
    FAILED = "FAILED"
    REFUNDED = "REFUNDED"


class PaymentRecordStateError(Exception):
    """Raised when a PaymentRecord is asked to transition from an invalid state."""


class PaymentRecordInvariantError(Exception):
    """Raised when PaymentRecord construction violates an invariant."""


class PaymentRecord(SQLModel, table=True):
    __tablename__ = "payment_records"

    id: UUID = Field(default_factory=uuid4, primary_key=True)
    order_id: UUID = Field(foreign_key="orders.id", index=True)
    amount: Decimal
    currency: str
    # TODO production: payment_method_token should be encrypted at rest.
    # The reference implementation stores it as plain text.
    payment_method_token: str = Field(max_length=128)
    status: PaymentStatus = Field(default=PaymentStatus.PENDING)
    gateway_reference: str | None = None
    failure_reason: str | None = None
    created_at: datetime = Field(default_factory=lambda: datetime.now(UTC))
    authorized_at: datetime | None = None
    failed_at: datetime | None = None
    refunded_at: datetime | None = None

    def __init__(self, **data: Any) -> None:
        amount = data.get("amount")
        if amount is not None and amount <= 0:
            raise PaymentRecordInvariantError("amount must be strictly positive")
        currency = data.get("currency", "")
        if not (isinstance(currency, str) and len(currency) == 3 and currency.isupper()):
            raise PaymentRecordInvariantError("currency must be a 3-letter uppercase ISO 4217 code")
        token = data.get("payment_method_token", "")
        if not (isinstance(token, str) and token.strip()):
            raise PaymentRecordInvariantError("payment_method_token must be non-empty")
        super().__init__(**data)

    def authorize(self, gateway_reference: str) -> None:
        if self.status != PaymentStatus.PENDING:
            raise PaymentRecordStateError(f"Cannot authorize payment in status {self.status.value}")
        if not gateway_reference.strip():
            raise PaymentRecordInvariantError("gateway_reference must be non-empty")
        self.status = PaymentStatus.AUTHORIZED
        self.gateway_reference = gateway_reference
        self.authorized_at = datetime.now(UTC)

    def fail(self, reason: str) -> None:
        if self.status != PaymentStatus.PENDING:
            raise PaymentRecordStateError(f"Cannot fail payment in status {self.status.value}")
        if not reason.strip():
            raise PaymentRecordInvariantError("failure reason must be non-empty")
        self.status = PaymentStatus.FAILED
        self.failure_reason = reason
        self.failed_at = datetime.now(UTC)

    def refund(self) -> None:
        if self.status != PaymentStatus.AUTHORIZED:
            raise PaymentRecordStateError(f"Cannot refund payment in status {self.status.value}")
        self.status = PaymentStatus.REFUNDED
        self.refunded_at = datetime.now(UTC)


def save_payment(session: Session, payment: PaymentRecord) -> None:
    """Persist a new or modified payment record. Caller is responsible for commit."""
    session.add(payment)
    session.flush()


def load_payment_by_id(session: Session, payment_id: UUID) -> PaymentRecord | None:
    return session.get(PaymentRecord, payment_id)


def load_payment_for_order(session: Session, order_id: UUID) -> PaymentRecord | None:
    """At most one payment per order. Returns None if absent."""
    stmt = select(PaymentRecord).where(PaymentRecord.order_id == order_id)
    return session.exec(stmt).one_or_none()
