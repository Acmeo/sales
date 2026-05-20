from datetime import UTC, datetime
from decimal import Decimal
from uuid import uuid4

import pytest

from sales.models.payment_record import (
    PaymentRecord,
    PaymentRecordInvariantError,
    PaymentRecordStateError,
    PaymentStatus,
)


def test_payment_is_pending_and_timestamped_on_creation() -> None:
    before = datetime.now(UTC)
    payment = PaymentRecord(
        order_id=uuid4(), amount=Decimal("10.00"), currency="USD", payment_method_token="pm-tok"
    )
    after = datetime.now(UTC)

    assert payment.status == PaymentStatus.PENDING
    assert payment.gateway_reference is None
    assert payment.failure_reason is None
    assert payment.authorized_at is None
    assert payment.failed_at is None
    assert payment.refunded_at is None
    assert before <= payment.created_at <= after


def test_payment_rejects_zero_amount() -> None:
    with pytest.raises(PaymentRecordInvariantError):
        PaymentRecord(order_id=uuid4(), amount=Decimal("0"), currency="USD")


def test_payment_rejects_negative_amount() -> None:
    with pytest.raises(PaymentRecordInvariantError):
        PaymentRecord(order_id=uuid4(), amount=Decimal("-1.00"), currency="USD")


def test_payment_rejects_currency_too_short() -> None:
    with pytest.raises(PaymentRecordInvariantError):
        PaymentRecord(order_id=uuid4(), amount=Decimal("10.00"), currency="US")


def test_payment_rejects_currency_too_long() -> None:
    with pytest.raises(PaymentRecordInvariantError):
        PaymentRecord(order_id=uuid4(), amount=Decimal("10.00"), currency="USDD")


def test_payment_rejects_lowercase_currency() -> None:
    with pytest.raises(PaymentRecordInvariantError):
        PaymentRecord(order_id=uuid4(), amount=Decimal("10.00"), currency="usd")


def test_authorize_pending_payment_sets_state_reference_and_timestamp() -> None:
    payment = PaymentRecord(
        order_id=uuid4(), amount=Decimal("10.00"), currency="USD", payment_method_token="pm-tok"
    )
    before = datetime.now(UTC)
    payment.authorize("ref-123")
    after = datetime.now(UTC)

    assert payment.status == PaymentStatus.AUTHORIZED
    assert payment.gateway_reference == "ref-123"
    assert payment.authorized_at is not None
    assert before <= payment.authorized_at <= after


def test_authorize_with_empty_reference_raises() -> None:
    payment = PaymentRecord(
        order_id=uuid4(), amount=Decimal("10.00"), currency="USD", payment_method_token="pm-tok"
    )
    with pytest.raises(PaymentRecordInvariantError):
        payment.authorize("   ")


def test_authorize_authorized_payment_raises() -> None:
    payment = PaymentRecord(
        order_id=uuid4(), amount=Decimal("10.00"), currency="USD", payment_method_token="pm-tok"
    )
    payment.authorize("ref-1")
    with pytest.raises(PaymentRecordStateError):
        payment.authorize("ref-2")


def test_authorize_failed_payment_raises() -> None:
    payment = PaymentRecord(
        order_id=uuid4(), amount=Decimal("10.00"), currency="USD", payment_method_token="pm-tok"
    )
    payment.fail("declined")
    with pytest.raises(PaymentRecordStateError):
        payment.authorize("ref")


def test_authorize_refunded_payment_raises() -> None:
    payment = PaymentRecord(
        order_id=uuid4(), amount=Decimal("10.00"), currency="USD", payment_method_token="pm-tok"
    )
    payment.authorize("ref-1")
    payment.refund()
    with pytest.raises(PaymentRecordStateError):
        payment.authorize("ref-2")


def test_fail_pending_payment_sets_state_reason_and_timestamp() -> None:
    payment = PaymentRecord(
        order_id=uuid4(), amount=Decimal("10.00"), currency="USD", payment_method_token="pm-tok"
    )
    before = datetime.now(UTC)
    payment.fail("declined")
    after = datetime.now(UTC)

    assert payment.status == PaymentStatus.FAILED
    assert payment.failure_reason == "declined"
    assert payment.failed_at is not None
    assert before <= payment.failed_at <= after


def test_fail_with_empty_reason_raises() -> None:
    payment = PaymentRecord(
        order_id=uuid4(), amount=Decimal("10.00"), currency="USD", payment_method_token="pm-tok"
    )
    with pytest.raises(PaymentRecordInvariantError):
        payment.fail("   ")


def test_fail_authorized_payment_raises() -> None:
    payment = PaymentRecord(
        order_id=uuid4(), amount=Decimal("10.00"), currency="USD", payment_method_token="pm-tok"
    )
    payment.authorize("ref-1")
    with pytest.raises(PaymentRecordStateError):
        payment.fail("declined")


def test_fail_failed_payment_raises() -> None:
    payment = PaymentRecord(
        order_id=uuid4(), amount=Decimal("10.00"), currency="USD", payment_method_token="pm-tok"
    )
    payment.fail("declined")
    with pytest.raises(PaymentRecordStateError):
        payment.fail("declined again")


def test_fail_refunded_payment_raises() -> None:
    payment = PaymentRecord(
        order_id=uuid4(), amount=Decimal("10.00"), currency="USD", payment_method_token="pm-tok"
    )
    payment.authorize("ref-1")
    payment.refund()
    with pytest.raises(PaymentRecordStateError):
        payment.fail("declined")


def test_refund_authorized_payment_sets_state_and_timestamp() -> None:
    payment = PaymentRecord(
        order_id=uuid4(), amount=Decimal("10.00"), currency="USD", payment_method_token="pm-tok"
    )
    payment.authorize("ref-1")
    before = datetime.now(UTC)
    payment.refund()
    after = datetime.now(UTC)

    assert payment.status == PaymentStatus.REFUNDED
    assert payment.refunded_at is not None
    assert before <= payment.refunded_at <= after


def test_refund_pending_payment_raises() -> None:
    payment = PaymentRecord(
        order_id=uuid4(), amount=Decimal("10.00"), currency="USD", payment_method_token="pm-tok"
    )
    with pytest.raises(PaymentRecordStateError):
        payment.refund()


def test_refund_failed_payment_raises() -> None:
    payment = PaymentRecord(
        order_id=uuid4(), amount=Decimal("10.00"), currency="USD", payment_method_token="pm-tok"
    )
    payment.fail("declined")
    with pytest.raises(PaymentRecordStateError):
        payment.refund()


def test_refund_refunded_payment_raises() -> None:
    payment = PaymentRecord(
        order_id=uuid4(), amount=Decimal("10.00"), currency="USD", payment_method_token="pm-tok"
    )
    payment.authorize("ref-1")
    payment.refund()
    with pytest.raises(PaymentRecordStateError):
        payment.refund()
