from __future__ import annotations

import json
from collections.abc import Callable, Iterator
from uuid import UUID, uuid4

import httpx
import pytest
import respx
from fastapi.testclient import TestClient
from httpx import Response
from sqlmodel import Session, select

from sales.api import create_app, get_session
from sales.models import Order, OrderStatus, PaymentRecord, PaymentStatus


@pytest.fixture
def client(session: Session, http_client_settings: None) -> Iterator[TestClient]:
    app = create_app()
    app.dependency_overrides[get_session] = lambda: session
    with TestClient(app) as c:
        yield c
    app.dependency_overrides.clear()


@pytest.fixture
def mount_happy_downstreams(
    mount_identity_success: Callable[..., None],
    mount_catalog_prices_success: Callable[..., None],
    mount_catalog_availability_success: Callable[..., None],
) -> Callable[..., None]:
    def _mount(
        *,
        customer_id: str,
        product_id: str,
        country_code: str = "ES",
        price: str = "50.00",
        available: int = 10,
        currency: str = "EUR",
    ) -> None:
        mount_identity_success(customer_id=customer_id, country_code=country_code)
        mount_catalog_prices_success(items=[(product_id, "Widget", price, currency)])
        mount_catalog_availability_success(items=[(product_id, available)])

    return _mount


@pytest.fixture
def post_order(client: TestClient) -> Callable[..., httpx.Response]:
    def _post(
        *,
        product_id: str,
        quantity: int = 2,
        token: str = "tok-api",
        payment_method_token: str = "pm-tok",
    ) -> httpx.Response:
        return client.post(
            "/v1/orders",
            headers={"Authorization": f"Bearer {token}"},
            json={
                "items": [{"product_id": product_id, "quantity": quantity}],
                "payment_method_token": payment_method_token,
            },
        )

    return _post


# --- Happy paths ---


def test_post_order_happy_path_returns_201_with_order(
    mount_happy_downstreams: Callable[..., None],
    mount_payment_success: Callable[..., None],
    post_order: Callable[..., httpx.Response],
) -> None:
    customer_id = str(uuid4())
    product_id = str(uuid4())
    mount_happy_downstreams(customer_id=customer_id, product_id=product_id)
    mount_payment_success()
    response = post_order(product_id=product_id)

    assert response.status_code == 201
    body = response.json()
    assert body["status"] == "CONFIRMED"
    assert UUID(body["order_id"])
    assert body["customer_id"] == customer_id
    assert body["currency"] == "EUR"
    assert body["subtotal"] == "100.00"
    assert body["tax"] == "21.00"
    assert body["total"] == "121.00"
    assert len(body["items"]) == 1
    assert body["items"][0]["product_id"] == product_id
    assert body["items"][0]["product_name"] == "Widget"
    assert body["items"][0]["quantity"] == 2
    assert body["items"][0]["unit_price"] == "50.00"


def test_post_order_propagates_bearer_token_to_identity(
    mount_happy_downstreams: Callable[..., None],
    mount_payment_success: Callable[..., None],
    post_order: Callable[..., httpx.Response],
    respx_router: respx.MockRouter,
) -> None:
    customer_id = str(uuid4())
    product_id = str(uuid4())
    mount_happy_downstreams(customer_id=customer_id, product_id=product_id)
    mount_payment_success()

    response = post_order(product_id=product_id, token="my-session-tok")

    assert response.status_code == 201
    identity_calls = [
        c for c in respx_router.calls if "/v1/sessions/validate" in str(c.request.url)
    ]
    assert identity_calls
    sent = json.loads(identity_calls[-1].request.content)
    assert sent == {"token": "my-session-tok"}


def test_get_order_by_id_returns_existing_order(
    mount_happy_downstreams: Callable[..., None],
    mount_payment_success: Callable[..., None],
    post_order: Callable[..., httpx.Response],
    client: TestClient,
) -> None:
    customer_id = str(uuid4())
    product_id = str(uuid4())
    mount_happy_downstreams(customer_id=customer_id, product_id=product_id)
    mount_payment_success()
    post_response = post_order(product_id=product_id)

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


def test_post_order_without_authorization_header_returns_401(
    client: TestClient, respx_router: respx.MockRouter
) -> None:
    response = client.post(
        "/v1/orders",
        json={
            "items": [{"product_id": str(uuid4()), "quantity": 1}],
            "payment_method_token": "pm-tok",
        },
    )
    assert response.status_code == 401
    identity_calls = [
        c for c in respx_router.calls if "/v1/sessions/validate" in str(c.request.url)
    ]
    assert not identity_calls


def test_post_order_with_non_bearer_authorization_returns_401(
    client: TestClient, respx_router: respx.MockRouter
) -> None:
    response = client.post(
        "/v1/orders",
        headers={"Authorization": "Basic xyz"},
        json={
            "items": [{"product_id": str(uuid4()), "quantity": 1}],
            "payment_method_token": "pm-tok",
        },
    )
    assert response.status_code == 401
    identity_calls = [
        c for c in respx_router.calls if "/v1/sessions/validate" in str(c.request.url)
    ]
    assert not identity_calls


def test_post_order_with_invalid_session_returns_401(
    mount_identity_invalid_session: Callable[[], None],
    post_order: Callable[..., httpx.Response],
) -> None:
    mount_identity_invalid_session()
    response = post_order(product_id=str(uuid4()))
    assert response.status_code == 401
    assert response.json()["detail"] == "session rejected"


# --- Pre-commit failures ---


def test_post_order_with_product_not_in_catalog_returns_422(
    mount_identity_success: Callable[..., None],
    mount_catalog_prices_success: Callable[..., None],
    mount_catalog_availability_success: Callable[..., None],
    post_order: Callable[..., httpx.Response],
) -> None:
    customer_id = str(uuid4())
    requested = str(uuid4())
    other = str(uuid4())
    mount_identity_success(customer_id=customer_id)
    mount_catalog_prices_success(items=[(other, "Other", "10.00", "EUR")])
    mount_catalog_availability_success(items=[(other, 100)])
    response = post_order(product_id=requested)
    assert response.status_code == 422
    assert "not priced by catalog" in response.json()["detail"]


def test_post_order_with_insufficient_availability_returns_409(
    mount_identity_success: Callable[..., None],
    mount_catalog_prices_success: Callable[..., None],
    mount_catalog_availability_success: Callable[..., None],
    post_order: Callable[..., httpx.Response],
) -> None:
    customer_id = str(uuid4())
    product_id = str(uuid4())
    mount_identity_success(customer_id=customer_id)
    mount_catalog_prices_success(items=[(product_id, "Widget", "10.00", "EUR")])
    mount_catalog_availability_success(items=[(product_id, 1)])
    response = post_order(product_id=product_id, quantity=5)
    assert response.status_code == 409
    assert "requested 5" in response.json()["detail"]


def test_post_order_with_currency_mismatch_returns_422(
    mount_identity_success: Callable[..., None],
    mount_catalog_prices_success: Callable[..., None],
    mount_catalog_availability_success: Callable[..., None],
    client: TestClient,
) -> None:
    customer_id = str(uuid4())
    p1, p2 = str(uuid4()), str(uuid4())
    mount_identity_success(customer_id=customer_id)
    mount_catalog_prices_success(
        items=[
            (p1, "Alpha", "10.00", "EUR"),
            (p2, "Beta", "20.00", "USD"),
        ]
    )
    mount_catalog_availability_success(items=[(p1, 10), (p2, 10)])
    response = client.post(
        "/v1/orders",
        headers={"Authorization": "Bearer tok"},
        json={
            "items": [
                {"product_id": p1, "quantity": 1},
                {"product_id": p2, "quantity": 1},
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


def test_post_order_with_identity_unavailable_returns_503(
    mount_identity_unavailable: Callable[[], None],
    post_order: Callable[..., httpx.Response],
) -> None:
    mount_identity_unavailable()
    response = post_order(product_id=str(uuid4()))
    assert response.status_code == 503
    assert response.json()["detail"] == "identity service unavailable"


def test_post_order_with_catalog_unavailable_returns_503(
    mount_identity_success: Callable[..., None],
    mount_catalog_prices_unavailable: Callable[[], None],
    post_order: Callable[..., httpx.Response],
) -> None:
    customer_id = str(uuid4())
    mount_identity_success(customer_id=customer_id)
    mount_catalog_prices_unavailable()
    response = post_order(product_id=str(uuid4()))
    assert response.status_code == 503
    assert response.json()["detail"] == "catalog service unavailable"


# --- Post-commit failures (with order_id in response) ---


def test_post_order_with_payment_declined_returns_402_with_order_id(
    mount_happy_downstreams: Callable[..., None],
    mount_payment_declined: Callable[..., None],
    post_order: Callable[..., httpx.Response],
    session: Session,
) -> None:
    customer_id = str(uuid4())
    product_id = str(uuid4())
    mount_happy_downstreams(customer_id=customer_id, product_id=product_id)
    mount_payment_declined(reason="insufficient_funds")
    response = post_order(product_id=product_id)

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
    mount_happy_downstreams: Callable[..., None],
    mount_payment_unavailable: Callable[[], None],
    post_order: Callable[..., httpx.Response],
    session: Session,
) -> None:
    customer_id = str(uuid4())
    product_id = str(uuid4())
    mount_happy_downstreams(customer_id=customer_id, product_id=product_id)
    mount_payment_unavailable()
    response = post_order(product_id=product_id)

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
    mount_happy_downstreams: Callable[..., None],
    respx_router: respx.MockRouter,
    post_order: Callable[..., httpx.Response],
    session: Session,
) -> None:
    customer_id = str(uuid4())
    product_id = str(uuid4())
    mount_happy_downstreams(customer_id=customer_id, product_id=product_id)
    respx_router.post("http://payments.test/v1/authorizations").mock(
        return_value=Response(200, json={"unexpected": "shape"})
    )
    response = post_order(product_id=product_id)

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


# --- Idempotency-Key on POST /v1/orders ---


def _post_with_key(
    client: TestClient, *, product_id: str, key: str, payment_method_token: str = "pm-tok"
) -> httpx.Response:
    return client.post(
        "/v1/orders",
        headers={"Authorization": "Bearer tok-api", "Idempotency-Key": key},
        json={
            "items": [{"product_id": product_id, "quantity": 2}],
            "payment_method_token": payment_method_token,
        },
    )


def test_post_order_without_idempotency_key_creates_two_orders_on_retry(
    mount_happy_downstreams: Callable[..., None],
    mount_payment_success: Callable[..., None],
    post_order: Callable[..., httpx.Response],
) -> None:
    """Baseline: no Idempotency-Key means each POST is independent.
    This is the failure mode the header exists to prevent."""
    customer_id = str(uuid4())
    product_id = str(uuid4())
    mount_happy_downstreams(customer_id=customer_id, product_id=product_id, available=10)
    mount_payment_success()

    r1 = post_order(product_id=product_id)
    r2 = post_order(product_id=product_id)

    assert r1.status_code == 201
    assert r2.status_code == 201
    assert r1.json()["order_id"] != r2.json()["order_id"]


def test_post_order_with_same_idempotency_key_replays_201(
    mount_happy_downstreams: Callable[..., None],
    mount_payment_success: Callable[..., None],
    client: TestClient,
    respx_router: respx.MockRouter,
) -> None:
    customer_id = str(uuid4())
    product_id = str(uuid4())
    mount_happy_downstreams(customer_id=customer_id, product_id=product_id, available=10)
    mount_payment_success()

    key = f"client-key-{uuid4()}"
    r1 = _post_with_key(client, product_id=product_id, key=key)
    r2 = _post_with_key(client, product_id=product_id, key=key)

    assert r1.status_code == 201
    assert r2.status_code == 201
    # Byte-identical replay: same order_id, same body.
    assert r1.json() == r2.json()

    # The downstream gateway was called exactly once. Replay does not
    # re-run place_order.
    gateway_calls = [c for c in respx_router.calls if "/v1/authorizations" in str(c.request.url)]
    assert len(gateway_calls) == 1


def test_post_order_with_different_idempotency_keys_creates_two_orders(
    mount_happy_downstreams: Callable[..., None],
    mount_payment_success: Callable[..., None],
    client: TestClient,
) -> None:
    customer_id = str(uuid4())
    product_id = str(uuid4())
    mount_happy_downstreams(customer_id=customer_id, product_id=product_id, available=10)
    mount_payment_success()

    r1 = _post_with_key(client, product_id=product_id, key=f"k1-{uuid4()}")
    r2 = _post_with_key(client, product_id=product_id, key=f"k2-{uuid4()}")

    assert r1.status_code == 201
    assert r2.status_code == 201
    assert r1.json()["order_id"] != r2.json()["order_id"]


def test_post_order_idempotency_replays_4xx_responses(
    mount_identity_success: Callable[..., None],
    mount_catalog_prices_success: Callable[..., None],
    mount_catalog_availability_success: Callable[..., None],
    mount_payment_success: Callable[..., None],
    client: TestClient,
) -> None:
    """4xx is terminal — the second call must replay the same 4xx, not
    re-run the flow (which could now succeed if downstream state
    changed)."""
    customer_id = str(uuid4())
    product_id = str(uuid4())
    mount_identity_success(customer_id=customer_id, country_code="ES")
    mount_catalog_prices_success(items=[(product_id, "Widget", "50.00", "EUR")])
    # Stock too low → 409.
    mount_catalog_availability_success(items=[(product_id, 1)])
    mount_payment_success()

    key = f"client-key-{uuid4()}"
    r1 = _post_with_key(client, product_id=product_id, key=key)
    r2 = _post_with_key(client, product_id=product_id, key=key)

    assert r1.status_code == 409
    assert r2.status_code == 409
    assert r1.json() == r2.json()
