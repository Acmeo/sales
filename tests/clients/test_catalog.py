from decimal import Decimal
from uuid import uuid4

import httpx
import pytest
import respx

from sales.clients.catalog import (
    CatalogProtocolError,
    CatalogUnavailable,
    ProductAvailability,
    ProductPrice,
    fetch_availability,
    fetch_prices,
)


def test_fetch_prices_happy_path_single_product(http_client_settings: None) -> None:
    product_id = str(uuid4())
    with respx.mock(base_url="http://catalog.test") as router:
        router.get("/v1/prices").mock(
            return_value=httpx.Response(
                200,
                json={
                    "prices": [
                        {
                            "product_id": product_id,
                            "product_name": "Widget",
                            "amount": "10.50",
                            "currency": "EUR",
                        }
                    ]
                },
            )
        )
        result = fetch_prices([product_id])
    assert result == [
        ProductPrice(
            product_id=product_id,
            product_name="Widget",
            amount=Decimal("10.50"),
            currency="EUR",
        )
    ]


def test_fetch_prices_happy_path_multiple_products(http_client_settings: None) -> None:
    p1, p2 = str(uuid4()), str(uuid4())
    with respx.mock(base_url="http://catalog.test") as router:
        route = router.get("/v1/prices").mock(
            return_value=httpx.Response(
                200,
                json={
                    "prices": [
                        {
                            "product_id": p1,
                            "product_name": "Alpha",
                            "amount": "1.00",
                            "currency": "EUR",
                        },
                        {
                            "product_id": p2,
                            "product_name": "Beta",
                            "amount": "2.34",
                            "currency": "EUR",
                        },
                    ]
                },
            )
        )
        result = fetch_prices([p1, p2])
    assert route.called
    assert {p.product_id for p in result} == {p1, p2}
    assert {p.amount for p in result} == {Decimal("1.00"), Decimal("2.34")}
    assert {p.product_name for p in result} == {"Alpha", "Beta"}


def test_fetch_prices_empty_list_makes_no_request(http_client_settings: None) -> None:
    with respx.mock(base_url="http://catalog.test", assert_all_called=False) as router:
        route = router.get("/v1/prices").mock(return_value=httpx.Response(200, json={}))
        result = fetch_prices([])
    assert result == []
    assert not route.called


def test_fetch_prices_accepts_non_uuid_string_ids(http_client_settings: None) -> None:
    """Catalog client treats product_id as an opaque string, not a UUID."""
    with respx.mock(base_url="http://catalog.test") as router:
        router.get("/v1/prices").mock(
            return_value=httpx.Response(
                200,
                json={
                    "prices": [
                        {
                            "product_id": "sku-abc-123",
                            "product_name": "Widget",
                            "amount": "9.99",
                            "currency": "EUR",
                        }
                    ]
                },
            )
        )
        result = fetch_prices(["sku-abc-123"])
    assert result[0].product_id == "sku-abc-123"


@pytest.mark.parametrize("status", [500, 502, 503, 504])
def test_fetch_prices_5xx_raises_unavailable(http_client_settings: None, status: int) -> None:
    with respx.mock(base_url="http://catalog.test") as router:
        router.get("/v1/prices").mock(return_value=httpx.Response(status))
        with pytest.raises(CatalogUnavailable):
            fetch_prices([str(uuid4())])


def test_fetch_prices_timeout_raises_unavailable(http_client_settings: None) -> None:
    with respx.mock(base_url="http://catalog.test") as router:
        router.get("/v1/prices").mock(side_effect=httpx.TimeoutException("timeout"))
        with pytest.raises(CatalogUnavailable):
            fetch_prices([str(uuid4())])


def test_fetch_prices_missing_prices_key_raises_protocol_error(
    http_client_settings: None,
) -> None:
    with respx.mock(base_url="http://catalog.test") as router:
        router.get("/v1/prices").mock(
            return_value=httpx.Response(200, json={"unexpected": "shape"})
        )
        with pytest.raises(CatalogProtocolError):
            fetch_prices([str(uuid4())])


def test_fetch_prices_invalid_json_raises_protocol_error(
    http_client_settings: None,
) -> None:
    with respx.mock(base_url="http://catalog.test") as router:
        router.get("/v1/prices").mock(
            return_value=httpx.Response(
                200, content=b"not json", headers={"content-type": "application/json"}
            )
        )
        with pytest.raises(CatalogProtocolError):
            fetch_prices([str(uuid4())])


def test_fetch_prices_404_raises_protocol_error(http_client_settings: None) -> None:
    with respx.mock(base_url="http://catalog.test") as router:
        router.get("/v1/prices").mock(return_value=httpx.Response(404))
        with pytest.raises(CatalogProtocolError):
            fetch_prices([str(uuid4())])


def test_fetch_availability_happy_path(http_client_settings: None) -> None:
    p1 = str(uuid4())
    with respx.mock(base_url="http://catalog.test") as router:
        router.get("/v1/availability").mock(
            return_value=httpx.Response(
                200,
                json={
                    "availability": [
                        {"product_id": p1, "available": 12},
                    ]
                },
            )
        )
        result = fetch_availability([p1])
    assert result == [ProductAvailability(product_id=p1, available=12)]


def test_fetch_availability_accepts_non_uuid_string_ids(
    http_client_settings: None,
) -> None:
    """Catalog client treats product_id as an opaque string, not a UUID."""
    with respx.mock(base_url="http://catalog.test") as router:
        router.get("/v1/availability").mock(
            return_value=httpx.Response(
                200,
                json={
                    "availability": [
                        {"product_id": "sku-abc-123", "available": 7},
                    ]
                },
            )
        )
        result = fetch_availability(["sku-abc-123"])
    assert result[0].product_id == "sku-abc-123"
    assert result[0].available == 7


def test_fetch_availability_empty_list_makes_no_request(
    http_client_settings: None,
) -> None:
    with respx.mock(base_url="http://catalog.test", assert_all_called=False) as router:
        route = router.get("/v1/availability").mock(return_value=httpx.Response(200, json={}))
        result = fetch_availability([])
    assert result == []
    assert not route.called
