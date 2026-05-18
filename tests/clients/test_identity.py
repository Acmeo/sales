from uuid import uuid4

import httpx
import pytest
import respx

from sales.clients.identity import (
    Customer,
    IdentityProtocolError,
    IdentityUnavailable,
    InvalidSession,
    validate_session,
)


def test_validate_session_happy_path(http_client_settings: None) -> None:
    customer_id = str(uuid4())
    with respx.mock(base_url="http://identity.test") as router:
        router.post("/v1/sessions/validate").mock(
            return_value=httpx.Response(
                200,
                json={
                    "customer_id": customer_id,
                    "email": "alice@example.com",
                    "country_code": "ES",
                },
            )
        )
        result = validate_session("session-token")
    assert result == Customer(customer_id=customer_id, email="alice@example.com", country_code="ES")


def test_validate_session_accepts_non_uuid_customer_id(
    http_client_settings: None,
) -> None:
    """Identity client treats customer_id as an opaque string, not a UUID.

    Identity may federate and emit namespaced ids like "google:user_12345";
    Sales must not impose UUID structure on identifiers it does not own.
    """
    with respx.mock(base_url="http://identity.test") as router:
        router.post("/v1/sessions/validate").mock(
            return_value=httpx.Response(
                200,
                json={
                    "customer_id": "google:user_12345",
                    "email": "alice@example.com",
                    "country_code": "ES",
                },
            )
        )
        result = validate_session("session-token")
    assert result.customer_id == "google:user_12345"


def test_validate_session_empty_token_makes_no_request(
    http_client_settings: None,
) -> None:
    with respx.mock(base_url="http://identity.test", assert_all_called=False) as router:
        route = router.post("/v1/sessions/validate")
        with pytest.raises(InvalidSession):
            validate_session("")
    assert not route.called


def test_validate_session_401_raises_invalid_session(http_client_settings: None) -> None:
    with respx.mock(base_url="http://identity.test") as router:
        router.post("/v1/sessions/validate").mock(
            return_value=httpx.Response(401, json={"error": "invalid_session"})
        )
        with pytest.raises(InvalidSession):
            validate_session("bad-token")


def test_validate_session_503_raises_unavailable(http_client_settings: None) -> None:
    with respx.mock(base_url="http://identity.test") as router:
        router.post("/v1/sessions/validate").mock(return_value=httpx.Response(503))
        with pytest.raises(IdentityUnavailable):
            validate_session("session-token")


def test_validate_session_timeout_raises_unavailable(http_client_settings: None) -> None:
    with respx.mock(base_url="http://identity.test") as router:
        router.post("/v1/sessions/validate").mock(side_effect=httpx.TimeoutException("timeout"))
        with pytest.raises(IdentityUnavailable):
            validate_session("session-token")


def test_validate_session_invalid_json_raises_protocol_error(
    http_client_settings: None,
) -> None:
    with respx.mock(base_url="http://identity.test") as router:
        router.post("/v1/sessions/validate").mock(
            return_value=httpx.Response(200, json={"unexpected": "shape"})
        )
        with pytest.raises(IdentityProtocolError):
            validate_session("session-token")


def test_validate_session_unexpected_status_raises_protocol_error(
    http_client_settings: None,
) -> None:
    with respx.mock(base_url="http://identity.test") as router:
        router.post("/v1/sessions/validate").mock(return_value=httpx.Response(418))
        with pytest.raises(IdentityProtocolError):
            validate_session("session-token")
