from __future__ import annotations

import json
from collections.abc import Iterator
from uuid import UUID, uuid4

import httpx
import pytest
import respx
from fastapi.testclient import TestClient
from httpx import Response
from sqlmodel import Session, select

from sales.api import create_app, get_session
from sales.order import Order, OrderStatus
from sales.payment_record import PaymentRecord, PaymentStatus


@pytest.fixture
def client(session: Session, http_client_settings: None) -> Iterator[TestClient]:
    app = create_app()
    app.dependency_overrides[get_session] = lambda: session
    with TestClient(app) as c:
        yield c
    app.dependency_overrides.clear()


def _identity_ok(customer_id: UUID, country_code: str = "ES") -> Response:
    return Response(
        200,
        json={
            "customer_id": str(customer_id),
            "email": "user@example.com",
            "country_code": country_code,
        },
    )


def _prices_ok(items: list[tuple[UUID, str, str, str]]) -> Response:
    return Response(
        200,
        json={
            "prices": [
                {
                    "product_id": str(pid),
                    "product_name": name,
                    "amount": amount,
                    "currency": currency,
                }
                for pid, name, amount, currency in items
            ]
        },
    )


def _availability_ok(items: list[tuple[UUID, int]]) -> Response:
    return Response(
        200,
        json={"availability": [{"product_id": str(pid), "available": qty} for pid, qty in items]},
    )


def _gateway_ok(reference: str = "gw_ref_api") -> Response:
    return Response(
        200,
        json={
            "authorization_id": str(uuid4()),
            "status": "authorized",
            "reference": reference,
        },
    )


def _mount_happy_downstreams(
    router: respx.MockRouter,
    customer_id: UUID,
    product_id: UUID,
    country_code: str = "ES",
    price: str = "50.00",
    available: int = 10,
    currency: str = "EUR",
) -> None:
    router.post("http://identity.test/v1/sessions/validate").mock(
        return_value=_identity_ok(customer_id, country_code=country_code)
    )
    router.get("http://catalog.test/v1/prices").mock(
        return_value=_prices_ok([(product_id, "Widget", price, currency)])
    )
    router.get("http://catalog.test/v1/availability").mock(
        return_value=_availability_ok([(product_id, available)])
    )


def _post_order(
    client: TestClient,
    *,
    product_id: UUID,
    quantity: int = 2,
    token: str = "tok-api",
    payment_method_token: str = "pm-tok",
) -> httpx.Response:
    return client.post(
        "/v1/orders",
        headers={"Authorization": f"Bearer {token}"},
        json={
            "items": [{"product_id": str(product_id), "quantity": quantity}],
            "payment_method_token": payment_method_token,
        },
    )


# --- Happy paths ---


def test_post_order_happy_path_returns_201_with_order(client: TestClient) -> None:
    customer_id = uuid4()
    product_id = uuid4()
    with respx.mock(assert_all_called=True) as router:
        _mount_happy_downstreams(router, customer_id, product_id)
        router.post("http://payments.test/v1/authorizations").mock(return_value=_gateway_ok())
        response = _post_order(client, product_id=product_id)

    assert response.status_code == 201
    body = response.json()
    assert body["status"] == "CONFIRMED"
    assert UUID(body["order_id"])
    assert body["customer_id"] == str(customer_id)
    assert body["currency"] == "EUR"
    assert body["subtotal"] == "100.00"
    assert body["tax"] == "21.00"
    assert body["total"] == "121.00"
    assert len(body["items"]) == 1
    assert body["items"][0]["product_id"] == str(product_id)
    assert body["items"][0]["product_name"] == "Widget"
    assert body["items"][0]["quantity"] == 2
    assert body["items"][0]["unit_price"] == "50.00"


def test_post_order_propagates_bearer_token_to_identity(client: TestClient) -> None:
    customer_id = uuid4()
    product_id = uuid4()
    with respx.mock(assert_all_called=True) as router:
        identity_route = router.post("http://identity.test/v1/sessions/validate").mock(
            return_value=_identity_ok(customer_id)
        )
        router.get("http://catalog.test/v1/prices").mock(
            return_value=_prices_ok([(product_id, "Widget", "50.00", "EUR")])
        )
        router.get("http://catalog.test/v1/availability").mock(
            return_value=_availability_ok([(product_id, 10)])
        )
        router.post("http://payments.test/v1/authorizations").mock(return_value=_gateway_ok())

        response = _post_order(client, product_id=product_id, token="my-session-tok")

    assert response.status_code == 201
    sent = json.loads(identity_route.calls.last.request.content)
    assert sent == {"token": "my-session-tok"}


def test_get_order_by_id_returns_existing_order(client: TestClient) -> None:
    customer_id = uuid4()
    product_id = uuid4()
    with respx.mock(assert_all_called=True) as router:
        _mount_happy_downstreams(router, customer_id, product_id)
        router.post("http://payments.test/v1/authorizations").mock(return_value=_gateway_ok())
        post_response = _post_order(client, product_id=product_id)

    assert post_response.status_code == 201
    order_id = post_response.json()["order_id"]

    get_response = client.get(f"/v1/orders/{order_id}")
    assert get_response.status_code == 200
    assert get_response.json()["order_id"] == order_id
    assert get_response.json()["status"] == "CONFIRMED"


def test_get_order_by_id_returns_404_for_missing_order(client: TestClient) -> None:
    response = client.get(f"/v1/orders/{uuid4()}")
    assert response.status_code == 404


# --- Auth failures ---


def test_post_order_without_authorization_header_returns_401(client: TestClient) -> None:
    with respx.mock(assert_all_called=False) as router:
        identity_route = router.post("http://identity.test/v1/sessions/validate")
        response = client.post(
            "/v1/orders",
            json={
                "items": [{"product_id": str(uuid4()), "quantity": 1}],
                "payment_method_token": "pm-tok",
            },
        )
    assert response.status_code == 401
    assert not identity_route.called


def test_post_order_with_non_bearer_authorization_returns_401(client: TestClient) -> None:
    with respx.mock(assert_all_called=False) as router:
        identity_route = router.post("http://identity.test/v1/sessions/validate")
        response = client.post(
            "/v1/orders",
            headers={"Authorization": "Basic xyz"},
            json={
                "items": [{"product_id": str(uuid4()), "quantity": 1}],
                "payment_method_token": "pm-tok",
            },
        )
    assert response.status_code == 401
    assert not identity_route.called


def test_post_order_with_invalid_session_returns_401(client: TestClient) -> None:
    with respx.mock(assert_all_called=False) as router:
        router.post("http://identity.test/v1/sessions/validate").mock(
            return_value=Response(401, json={"error": "invalid_session"})
        )
        response = _post_order(client, product_id=uuid4())
    assert response.status_code == 401
    assert response.json()["detail"] == "session rejected"


# --- Pre-commit failures ---


def test_post_order_with_product_not_in_catalog_returns_422(client: TestClient) -> None:
    customer_id = uuid4()
    requested = uuid4()
    other = uuid4()
    with respx.mock(assert_all_called=False) as router:
        router.post("http://identity.test/v1/sessions/validate").mock(
            return_value=_identity_ok(customer_id)
        )
        router.get("http://catalog.test/v1/prices").mock(
            return_value=_prices_ok([(other, "Other", "10.00", "EUR")])
        )
        router.get("http://catalog.test/v1/availability").mock(
            return_value=_availability_ok([(other, 100)])
        )
        response = _post_order(client, product_id=requested)
    assert response.status_code == 422
    assert "not priced by catalog" in response.json()["detail"]


def test_post_order_with_insufficient_availability_returns_409(client: TestClient) -> None:
    customer_id = uuid4()
    product_id = uuid4()
    with respx.mock(assert_all_called=False) as router:
        router.post("http://identity.test/v1/sessions/validate").mock(
            return_value=_identity_ok(customer_id)
        )
        router.get("http://catalog.test/v1/prices").mock(
            return_value=_prices_ok([(product_id, "Widget", "10.00", "EUR")])
        )
        router.get("http://catalog.test/v1/availability").mock(
            return_value=_availability_ok([(product_id, 1)])
        )
        response = _post_order(client, product_id=product_id, quantity=5)
    assert response.status_code == 409
    assert "requested 5" in response.json()["detail"]


def test_post_order_with_currency_mismatch_returns_422(client: TestClient) -> None:
    customer_id = uuid4()
    p1, p2 = uuid4(), uuid4()
    with respx.mock(assert_all_called=False) as router:
        router.post("http://identity.test/v1/sessions/validate").mock(
            return_value=_identity_ok(customer_id)
        )
        router.get("http://catalog.test/v1/prices").mock(
            return_value=_prices_ok(
                [
                    (p1, "Alpha", "10.00", "EUR"),
                    (p2, "Beta", "20.00", "USD"),
                ]
            )
        )
        router.get("http://catalog.test/v1/availability").mock(
            return_value=_availability_ok([(p1, 10), (p2, 10)])
        )
        response = client.post(
            "/v1/orders",
            headers={"Authorization": "Bearer tok"},
            json={
                "items": [
                    {"product_id": str(p1), "quantity": 1},
                    {"product_id": str(p2), "quantity": 1},
                ],
                "payment_method_token": "pm-tok",
            },
        )
    assert response.status_code == 422
    assert "mixed currencies" in response.json()["detail"]


def test_post_order_with_empty_cart_returns_422(client: TestClient) -> None:
    response = client.post(
        "/v1/orders",
        headers={"Authorization": "Bearer tok"},
        json={"items": [], "payment_method_token": "pm-tok"},
    )
    assert response.status_code == 422


def test_post_order_with_identity_unavailable_returns_503(client: TestClient) -> None:
    with respx.mock(assert_all_called=False) as router:
        router.post("http://identity.test/v1/sessions/validate").mock(return_value=Response(503))
        response = _post_order(client, product_id=uuid4())
    assert response.status_code == 503
    assert response.json()["detail"] == "identity service unavailable"


def test_post_order_with_catalog_unavailable_returns_503(client: TestClient) -> None:
    customer_id = uuid4()
    with respx.mock(assert_all_called=False) as router:
        router.post("http://identity.test/v1/sessions/validate").mock(
            return_value=_identity_ok(customer_id)
        )
        router.get("http://catalog.test/v1/prices").mock(return_value=Response(503))
        response = _post_order(client, product_id=uuid4())
    assert response.status_code == 503
    assert response.json()["detail"] == "catalog service unavailable"


# --- Post-commit failures (with order_id in response) ---


def test_post_order_with_payment_declined_returns_402_with_order_id(
    client: TestClient, session: Session
) -> None:
    customer_id = uuid4()
    product_id = uuid4()
    with respx.mock(assert_all_called=False) as router:
        _mount_happy_downstreams(router, customer_id, product_id)
        router.post("http://payments.test/v1/authorizations").mock(
            return_value=Response(402, json={"status": "declined", "reason": "insufficient_funds"})
        )
        response = _post_order(client, product_id=product_id)

    assert response.status_code == 402
    body = response.json()
    assert body["status"] == "cancelled"
    assert UUID(body["order_id"])
    assert "insufficient_funds" in body["detail"]

    # Order exists and is CANCELLED.
    order_id = UUID(body["order_id"])
    session.expire_all()
    db_order = session.exec(select(Order).where(Order.id == order_id)).one()
    assert db_order.status == OrderStatus.CANCELLED


def test_post_order_with_gateway_unavailable_returns_503_with_pending_status(
    client: TestClient, session: Session
) -> None:
    customer_id = uuid4()
    product_id = uuid4()
    with respx.mock(assert_all_called=False) as router:
        _mount_happy_downstreams(router, customer_id, product_id)
        router.post("http://payments.test/v1/authorizations").mock(return_value=Response(503))
        response = _post_order(client, product_id=product_id)

    assert response.status_code == 503
    body = response.json()
    assert body["status"] == "pending"
    assert UUID(body["order_id"])
    assert "pending reconciliation" in body["detail"]

    order_id = UUID(body["order_id"])
    session.expire_all()
    db_order = session.exec(select(Order).where(Order.id == order_id)).one()
    assert db_order.status == OrderStatus.PENDING
    db_payment = session.exec(select(PaymentRecord).where(PaymentRecord.order_id == order_id)).one()
    assert db_payment.status == PaymentStatus.PENDING


def test_post_order_with_gateway_protocol_error_returns_502_with_pending_status(
    client: TestClient, session: Session
) -> None:
    customer_id = uuid4()
    product_id = uuid4()
    with respx.mock(assert_all_called=False) as router:
        _mount_happy_downstreams(router, customer_id, product_id)
        router.post("http://payments.test/v1/authorizations").mock(
            return_value=Response(200, json={"unexpected": "shape"})
        )
        response = _post_order(client, product_id=product_id)

    assert response.status_code == 502
    body = response.json()
    assert body["status"] == "pending"
    assert UUID(body["order_id"])

    order_id = UUID(body["order_id"])
    session.expire_all()
    db_order = session.exec(select(Order).where(Order.id == order_id)).one()
    assert db_order.status == OrderStatus.PENDING


# --- Validation ---


def test_post_order_with_invalid_body_returns_422(client: TestClient) -> None:
    response = client.post(
        "/v1/orders",
        headers={"Authorization": "Bearer tok"},
        json={"items": [{"product_id": str(uuid4()), "quantity": 1}]},  # no payment_method_token
    )
    assert response.status_code == 422


def test_post_order_with_zero_quantity_returns_422(client: TestClient) -> None:
    response = client.post(
        "/v1/orders",
        headers={"Authorization": "Bearer tok"},
        json={
            "items": [{"product_id": str(uuid4()), "quantity": 0}],
            "payment_method_token": "pm-tok",
        },
    )
    assert response.status_code == 422


# --- Healthchecks ---


def test_get_health_returns_200(client: TestClient) -> None:
    response = client.get("/v1/health")
    assert response.status_code == 200
    assert response.json() == {"status": "ok"}


def test_get_ready_returns_200_when_db_is_up(client: TestClient) -> None:
    response = client.get("/v1/ready")
    assert response.status_code == 200
    assert response.json() == {"status": "ready"}
