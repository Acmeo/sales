"""FastAPI router for the Sales HTTP API.

Exposes POST /v1/orders and GET /v1/orders/{order_id} as the sales-api
process. Translates request bodies into place_order invocations and
maps internal exceptions to coherent HTTP responses.

When place_order propagates an exception after its first commit
(anything originating from the gateway call, or any failure
thereafter), the order already exists in DB as PENDING. To allow the
client to reference that order in error responses, this endpoint
generates the order_id locally and passes it to place_order rather
than letting place_order generate it. The id is then available in any
error branch regardless of where the failure happened.

Idempotency-Key (optional, client-supplied header): when present, the
endpoint dedupes retries at the public boundary. The terminal response
(2xx / 4xx) is stored keyed by the header value; subsequent calls with
the same key replay the stored response byte-for-byte instead of
re-running place_order. 5xx is never stored (transient by contract),
so a retry after a 5xx can reach a different outcome.
"""

from __future__ import annotations

from typing import Annotated, Any
from uuid import UUID, uuid4

from fastapi import APIRouter, Header, HTTPException, status
from fastapi.responses import JSONResponse
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError

from sales.api.dependencies import SessionDep, TokenDep
from sales.api.schemas import OrderResponse, PlaceOrderRequest
from sales.clients.catalog import CatalogUnavailable
from sales.clients.identity import IdentityUnavailable, InvalidSession
from sales.clients.payment_gateway import (
    PaymentDeclined,
    PaymentGatewayProtocolError,
    PaymentGatewayUnavailable,
)
from sales.models import (
    load_idempotent_response,
    load_order_by_id,
    load_payment_for_order,
    store_idempotent_response,
)
from sales.place_order import (
    CurrencyMismatch,
    InsufficientAvailability,
    OrderRequestItem,
    ProductNotInCatalog,
    place_order,
)

router = APIRouter(prefix="/v1")


def _post_order_body(
    body: PlaceOrderRequest,
    session: SessionDep,
    session_token: TokenDep,
) -> tuple[int, dict[str, Any]]:
    """Core of POST /v1/orders. Returns (status, response_body).

    Split out from the route so the idempotency wrapper can persist the
    terminal response uniformly regardless of which branch produced it.
    """
    order_id = uuid4()
    request_items = [
        OrderRequestItem(product_id=it.product_id, quantity=it.quantity) for it in body.items
    ]
    try:
        order = place_order(
            session=session,
            session_token=session_token,
            items=request_items,
            payment_method_token=body.payment_method_token,
            discount_percent=body.discount_percent,
            order_id=order_id,
        )
    # --- pre-first-commit failures (no order in DB) ---
    except InvalidSession:
        return 401, {"detail": "session rejected"}
    except IdentityUnavailable:
        return 503, {"detail": "identity service unavailable"}
    except CatalogUnavailable:
        return 503, {"detail": "catalog service unavailable"}
    except ProductNotInCatalog as exc:
        return 422, {"detail": str(exc)}
    except CurrencyMismatch as exc:
        return 422, {"detail": str(exc)}
    except InsufficientAvailability as exc:
        if "cart is empty" in str(exc):
            return 422, {"detail": "cart is empty"}
        return 409, {"detail": str(exc)}
    # --- post-first-commit failures (order is PENDING in DB) ---
    except PaymentDeclined as exc:
        return 402, {
            "detail": str(exc),
            "order_id": str(order_id),
            "status": "cancelled",
        }
    except PaymentGatewayUnavailable:
        return 503, {
            "detail": "payment gateway unavailable; order pending reconciliation",
            "order_id": str(order_id),
            "status": "pending",
        }
    except PaymentGatewayProtocolError:
        return 502, {
            "detail": "payment gateway protocol error; order pending reconciliation",
            "order_id": str(order_id),
            "status": "pending",
        }
    except Exception:
        return 500, {
            "detail": "internal error; order pending reconciliation",
            "order_id": str(order_id),
            "status": "pending",
        }

    # Success path. The currency was decided inside place_order from the
    # catalog response; rather than threading it back through the return
    # value, we read it from the persisted PaymentRecord.
    payment = load_payment_for_order(session, order.id)
    assert payment is not None, "payment was persisted by place_order"
    body_dict: dict[str, Any] = OrderResponse.from_order(
        order, currency=payment.currency
    ).model_dump(mode="json")
    return 201, body_dict


def _is_terminal(status_code: int) -> bool:
    """Cache 2xx and 4xx; never 5xx (transient by contract, same rule
    the fake-payment-gateway README documents at the write-side
    boundary). 3xx is theoretically terminal too, but Sales never
    returns it."""
    return 200 <= status_code < 500


@router.post(
    "/orders",
    status_code=status.HTTP_201_CREATED,
    response_model=None,
)
def post_order(
    body: PlaceOrderRequest,
    session: SessionDep,
    session_token: TokenDep,
    idempotency_key: Annotated[str | None, Header(alias="Idempotency-Key")] = None,
) -> JSONResponse:
    # If the client supplied an Idempotency-Key, try to replay the
    # previously-stored response first.
    if idempotency_key:
        stored = load_idempotent_response(session, idempotency_key)
        if stored is not None:
            return JSONResponse(
                status_code=stored.response_status,
                content=stored.response_body,
            )

    status_code, response_body = _post_order_body(body, session, session_token)

    # Store the terminal response so a retried POST with the same key
    # replays this exact result instead of creating a second order. On
    # an IntegrityError (a concurrent request raced to insert the same
    # key first), reload the winner's stored response and return that.
    if idempotency_key and _is_terminal(status_code):
        try:
            store_idempotent_response(
                session,
                key=idempotency_key,
                status=status_code,
                body=response_body,
            )
            session.commit()
        except IntegrityError:
            session.rollback()
            stored = load_idempotent_response(session, idempotency_key)
            if stored is not None:
                return JSONResponse(
                    status_code=stored.response_status,
                    content=stored.response_body,
                )
            # Should not happen: IntegrityError on insert without a
            # row present afterwards. Fall through and return what
            # this attempt produced.

    return JSONResponse(status_code=status_code, content=response_body)


@router.get("/orders/{order_id}")
def get_order(order_id: UUID, session: SessionDep) -> OrderResponse:
    order = load_order_by_id(session, order_id)
    if order is None:
        raise HTTPException(status_code=404, detail=f"order {order_id} not found")
    payment = load_payment_for_order(session, order.id)
    currency = payment.currency if payment else ""
    return OrderResponse.from_order(order, currency=currency)


# --- Healthchecks ---


@router.get("/health")
def health() -> dict[str, str]:
    """Liveness probe. Returns 200 if the process is running."""
    return {"status": "ok"}


@router.get("/ready")
def ready(session: SessionDep) -> dict[str, str]:
    """Readiness probe. Returns 200 if the DB responds to a trivial query."""
    try:
        session.exec(text("SELECT 1"))  # type: ignore[call-overload]
    except Exception as exc:
        raise HTTPException(status_code=503, detail="database not ready") from exc
    return {"status": "ready"}
