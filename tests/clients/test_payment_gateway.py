from decimal import Decimal
from uuid import uuid4

import httpx
import pytest
import respx

from sales.clients.payment_gateway import (
    PaymentAuthorization,
    PaymentDeclined,
    PaymentGatewayProtocolError,
    PaymentGatewayUnavailable,
    authorize,
)


def test_authorize_happy_path_sends_idempotency_and_string_amount(
    http_client_settings: None,
) -> None:
    authorization_id = str(uuid4())
    idempotency_key = uuid4()
    with respx.mock(base_url="http://payments.test") as router:
        route = router.post("/v1/authorizations").mock(
            return_value=httpx.Response(
                200,
                json={
                    "authorization_id": authorization_id,
                    "status": "authorized",
                    "reference": "ref-123",
                },
            )
        )
        result = authorize(
            amount=Decimal("100.50"),
            currency="EUR",
            payment_method_token="tok-1",
            idempotency_key=idempotency_key,
        )

    assert result == PaymentAuthorization(
        authorization_id=authorization_id, status="authorized", reference="ref-123"
    )
    assert route.called
    request = route.calls.last.request
    assert request.headers["Idempotency-Key"] == str(idempotency_key)
    import json

    body = json.loads(request.content)
    assert body == {
        "amount": "100.50",
        "currency": "EUR",
        "payment_method_token": "tok-1",
    }


def test_authorize_zero_amount_makes_no_request(http_client_settings: None) -> None:
    with respx.mock(base_url="http://payments.test", assert_all_called=False) as router:
        route = router.post("/v1/authorizations")
        with pytest.raises(PaymentGatewayProtocolError):
            authorize(
                amount=Decimal("0"),
                currency="EUR",
                payment_method_token="tok-1",
                idempotency_key=uuid4(),
            )
    assert not route.called


def test_authorize_negative_amount_makes_no_request(http_client_settings: None) -> None:
    with respx.mock(base_url="http://payments.test", assert_all_called=False) as router:
        route = router.post("/v1/authorizations")
        with pytest.raises(PaymentGatewayProtocolError):
            authorize(
                amount=Decimal("-1.00"),
                currency="EUR",
                payment_method_token="tok-1",
                idempotency_key=uuid4(),
            )
    assert not route.called


def test_authorize_empty_currency_makes_no_request(http_client_settings: None) -> None:
    with respx.mock(base_url="http://payments.test", assert_all_called=False) as router:
        route = router.post("/v1/authorizations")
        with pytest.raises(PaymentGatewayProtocolError):
            authorize(
                amount=Decimal("10.00"),
                currency="",
                payment_method_token="tok-1",
                idempotency_key=uuid4(),
            )
    assert not route.called


def test_authorize_empty_payment_method_token_makes_no_request(
    http_client_settings: None,
) -> None:
    with respx.mock(base_url="http://payments.test", assert_all_called=False) as router:
        route = router.post("/v1/authorizations")
        with pytest.raises(PaymentGatewayProtocolError):
            authorize(
                amount=Decimal("10.00"),
                currency="EUR",
                payment_method_token="",
                idempotency_key=uuid4(),
            )
    assert not route.called


def test_authorize_402_raises_payment_declined_with_reason(
    http_client_settings: None,
) -> None:
    with respx.mock(base_url="http://payments.test") as router:
        router.post("/v1/authorizations").mock(
            return_value=httpx.Response(
                402, json={"status": "declined", "reason": "insufficient_funds"}
            )
        )
        with pytest.raises(PaymentDeclined) as exc_info:
            authorize(
                amount=Decimal("10.00"),
                currency="EUR",
                payment_method_token="tok-1",
                idempotency_key=uuid4(),
            )
    assert exc_info.value.reason == "insufficient_funds"


def test_authorize_402_with_invalid_json_raises_protocol_error(
    http_client_settings: None,
) -> None:
    with respx.mock(base_url="http://payments.test") as router:
        router.post("/v1/authorizations").mock(
            return_value=httpx.Response(402, json={"status": "declined"})
        )
        with pytest.raises(PaymentGatewayProtocolError):
            authorize(
                amount=Decimal("10.00"),
                currency="EUR",
                payment_method_token="tok-1",
                idempotency_key=uuid4(),
            )


def test_authorize_503_raises_unavailable(http_client_settings: None) -> None:
    with respx.mock(base_url="http://payments.test") as router:
        router.post("/v1/authorizations").mock(return_value=httpx.Response(503))
        with pytest.raises(PaymentGatewayUnavailable):
            authorize(
                amount=Decimal("10.00"),
                currency="EUR",
                payment_method_token="tok-1",
                idempotency_key=uuid4(),
            )


def test_authorize_timeout_raises_unavailable(http_client_settings: None) -> None:
    with respx.mock(base_url="http://payments.test") as router:
        router.post("/v1/authorizations").mock(side_effect=httpx.TimeoutException("timeout"))
        with pytest.raises(PaymentGatewayUnavailable):
            authorize(
                amount=Decimal("10.00"),
                currency="EUR",
                payment_method_token="tok-1",
                idempotency_key=uuid4(),
            )


def test_authorize_200_invalid_json_raises_protocol_error(
    http_client_settings: None,
) -> None:
    with respx.mock(base_url="http://payments.test") as router:
        router.post("/v1/authorizations").mock(
            return_value=httpx.Response(200, json={"unexpected": "shape"})
        )
        with pytest.raises(PaymentGatewayProtocolError):
            authorize(
                amount=Decimal("10.00"),
                currency="EUR",
                payment_method_token="tok-1",
                idempotency_key=uuid4(),
            )


def test_authorize_unexpected_status_raises_protocol_error(
    http_client_settings: None,
) -> None:
    with respx.mock(base_url="http://payments.test") as router:
        router.post("/v1/authorizations").mock(return_value=httpx.Response(418))
        with pytest.raises(PaymentGatewayProtocolError):
            authorize(
                amount=Decimal("10.00"),
                currency="EUR",
                payment_method_token="tok-1",
                idempotency_key=uuid4(),
            )
