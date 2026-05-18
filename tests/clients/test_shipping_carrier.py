import json
from uuid import uuid4

import httpx
import pytest
import respx

from sales.clients.shipping_carrier import (
    Shipment,
    ShipmentItem,
    ShippingCarrierProtocolError,
    ShippingCarrierUnavailable,
    arrange_shipment,
)


def test_arrange_shipment_happy_path_returns_shipment(
    http_client_settings: None,
) -> None:
    order_id = uuid4()
    with respx.mock(base_url="http://shipping.test") as router:
        router.post("/v1/shipments").mock(
            return_value=httpx.Response(
                200,
                json={
                    "tracking_number": "TRK-001",
                    "carrier_reference": "carrier-ref-1",
                    "estimated_delivery_at": "2026-05-25T10:00:00+00:00",
                },
            )
        )
        result = arrange_shipment(
            order_id=order_id,
            customer_id=str(uuid4()),
            items=[ShipmentItem(product_id=str(uuid4()), quantity=2)],
        )
    assert isinstance(result, Shipment)
    assert result.tracking_number == "TRK-001"
    assert result.carrier_reference == "carrier-ref-1"
    assert result.estimated_delivery_at.tzinfo is not None


def test_arrange_shipment_sends_idempotency_key_and_body(
    http_client_settings: None,
) -> None:
    order_id = uuid4()
    customer_id = "cust-xyz"
    product_id = "sku-1"
    with respx.mock(base_url="http://shipping.test") as router:
        route = router.post("/v1/shipments").mock(
            return_value=httpx.Response(
                200,
                json={
                    "tracking_number": "TRK-123",
                    "carrier_reference": "carrier-ref-1",
                    "estimated_delivery_at": "2026-05-25T10:00:00+00:00",
                },
            )
        )
        arrange_shipment(
            order_id=order_id,
            customer_id=customer_id,
            items=[ShipmentItem(product_id=product_id, quantity=3)],
        )
    request = route.calls.last.request
    assert request.headers["Idempotency-Key"] == str(order_id)
    body = json.loads(request.content)
    assert body == {
        "order_id": str(order_id),
        "customer_id": customer_id,
        "items": [{"product_id": product_id, "quantity": 3}],
    }


def test_arrange_shipment_with_empty_items_raises_protocol_error_without_request(
    http_client_settings: None,
) -> None:
    with respx.mock(base_url="http://shipping.test", assert_all_called=False) as router:
        route = router.post("/v1/shipments")
        with pytest.raises(ShippingCarrierProtocolError):
            arrange_shipment(order_id=uuid4(), customer_id="c", items=[])
    assert not route.called


@pytest.mark.parametrize("status", [500, 502, 503, 504])
def test_arrange_shipment_5xx_raises_unavailable(http_client_settings: None, status: int) -> None:
    with respx.mock(base_url="http://shipping.test") as router:
        router.post("/v1/shipments").mock(return_value=httpx.Response(status))
        with pytest.raises(ShippingCarrierUnavailable):
            arrange_shipment(
                order_id=uuid4(),
                customer_id="c",
                items=[ShipmentItem(product_id="p", quantity=1)],
            )


def test_arrange_shipment_timeout_raises_unavailable(
    http_client_settings: None,
) -> None:
    with respx.mock(base_url="http://shipping.test") as router:
        router.post("/v1/shipments").mock(side_effect=httpx.TimeoutException("timeout"))
        with pytest.raises(ShippingCarrierUnavailable):
            arrange_shipment(
                order_id=uuid4(),
                customer_id="c",
                items=[ShipmentItem(product_id="p", quantity=1)],
            )


def test_arrange_shipment_invalid_json_raises_protocol_error(
    http_client_settings: None,
) -> None:
    with respx.mock(base_url="http://shipping.test") as router:
        router.post("/v1/shipments").mock(
            return_value=httpx.Response(200, json={"unexpected": "shape"})
        )
        with pytest.raises(ShippingCarrierProtocolError):
            arrange_shipment(
                order_id=uuid4(),
                customer_id="c",
                items=[ShipmentItem(product_id="p", quantity=1)],
            )


def test_arrange_shipment_unexpected_status_raises_protocol_error(
    http_client_settings: None,
) -> None:
    with respx.mock(base_url="http://shipping.test") as router:
        router.post("/v1/shipments").mock(return_value=httpx.Response(418))
        with pytest.raises(ShippingCarrierProtocolError):
            arrange_shipment(
                order_id=uuid4(),
                customer_id="c",
                items=[ShipmentItem(product_id="p", quantity=1)],
            )


def test_arrange_shipment_accepts_non_uuid_string_product_ids(
    http_client_settings: None,
) -> None:
    """Carrier client treats product_id as an opaque string, not a UUID."""
    with respx.mock(base_url="http://shipping.test") as router:
        route = router.post("/v1/shipments").mock(
            return_value=httpx.Response(
                200,
                json={
                    "tracking_number": "TRK-OPAQUE",
                    "carrier_reference": "carrier-ref-1",
                    "estimated_delivery_at": "2026-05-25T10:00:00+00:00",
                },
            )
        )
        result = arrange_shipment(
            order_id=uuid4(),
            customer_id="cust-1",
            items=[
                ShipmentItem(product_id="sku-abc-123", quantity=1),
                ShipmentItem(product_id="catalog:item:42", quantity=4),
            ],
        )
    assert result.tracking_number == "TRK-OPAQUE"
    body = json.loads(route.calls.last.request.content)
    assert [it["product_id"] for it in body["items"]] == ["sku-abc-123", "catalog:item:42"]
