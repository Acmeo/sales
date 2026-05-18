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
"""

from __future__ import annotations

from uuid import UUID, uuid4

from fastapi import APIRouter, HTTPException, status
from fastapi.responses import JSONResponse
from sqlalchemy import text

from sales.api.dependencies import SessionDep, TokenDep
from sales.api.schemas import OrderResponse, PlaceOrderRequest
from sales.clients.catalog import CatalogUnavailable
from sales.clients.identity import IdentityUnavailable, InvalidSession
from sales.clients.payment_gateway import (
    PaymentDeclined,
    PaymentGatewayProtocolError,
    PaymentGatewayUnavailable,
)
from sales.order import load_order_by_id
from sales.payment_record import load_payment_for_order
from sales.place_order import (
    CurrencyMismatch,
    InsufficientAvailability,
    OrderRequestItem,
    ProductNotInCatalog,
    place_order,
)

router = APIRouter(prefix="/v1")


@router.post(
    "/orders",
    status_code=status.HTTP_201_CREATED,
    response_model=None,
)
def post_order(
    body: PlaceOrderRequest,
    session: SessionDep,
    session_token: TokenDep,
) -> OrderResponse | JSONResponse:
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
    except InvalidSession as exc:
        raise HTTPException(status_code=401, detail="session rejected") from exc
    except IdentityUnavailable as exc:
        raise HTTPException(status_code=503, detail="identity service unavailable") from exc
    except CatalogUnavailable as exc:
        raise HTTPException(status_code=503, detail="catalog service unavailable") from exc
    except ProductNotInCatalog as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    except CurrencyMismatch as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    except InsufficientAvailability as exc:
        if "cart is empty" in str(exc):
            raise HTTPException(status_code=422, detail="cart is empty") from exc
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    # --- post-first-commit failures (order is PENDING in DB) ---
    except PaymentDeclined as exc:
        return JSONResponse(
            status_code=402,
            content={
                "detail": str(exc),
                "order_id": str(order_id),
                "status": "cancelled",
            },
        )
    except PaymentGatewayUnavailable:
        return JSONResponse(
            status_code=503,
            content={
                "detail": "payment gateway unavailable; order pending reconciliation",
                "order_id": str(order_id),
                "status": "pending",
            },
        )
    except PaymentGatewayProtocolError:
        return JSONResponse(
            status_code=502,
            content={
                "detail": "payment gateway protocol error; order pending reconciliation",
                "order_id": str(order_id),
                "status": "pending",
            },
        )
    except Exception:
        return JSONResponse(
            status_code=500,
            content={
                "detail": "internal error; order pending reconciliation",
                "order_id": str(order_id),
                "status": "pending",
            },
        )

    # Success path. The currency was decided inside place_order from the
    # catalog response; rather than threading it back through the return
    # value, we read it from the persisted PaymentRecord. Acceptable extra
    # query in exchange for not widening place_order's return type.
    payment = load_payment_for_order(session, order.id)
    assert payment is not None, "payment was persisted by place_order"
    return OrderResponse.from_order(order, currency=payment.currency)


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
