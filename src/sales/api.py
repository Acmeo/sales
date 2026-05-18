"""HTTP frontend for Sales.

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

The loop/server entry point (uvicorn invocation, signal handling,
docker entrypoint) lives in a later prompt; tests wire the session
dependency directly via app.dependency_overrides.
"""

from __future__ import annotations

from collections.abc import Iterator
from datetime import datetime
from decimal import ROUND_HALF_UP, Decimal
from typing import Annotated
from uuid import UUID, uuid4

from fastapi import APIRouter, Depends, FastAPI, Header, HTTPException, status
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import text
from sqlmodel import Session

from sales.catalog_client import CatalogUnavailable
from sales.identity_client import IdentityUnavailable, InvalidSession
from sales.order import Order, OrderStatus, load_order_by_id
from sales.payment_gateway_client import (
    PaymentDeclined,
    PaymentGatewayProtocolError,
    PaymentGatewayUnavailable,
)
from sales.payment_record import load_payment_for_order
from sales.place_order import (
    CurrencyMismatch,
    InsufficientAvailability,
    OrderRequestItem,
    ProductNotInCatalog,
    place_order,
)

router = APIRouter(prefix="/v1")


# --- Schemas ---


class OrderItemRequest(BaseModel):
    product_id: str = Field(min_length=1)
    quantity: int = Field(ge=1)


class PlaceOrderRequest(BaseModel):
    items: list[OrderItemRequest] = Field(min_length=1)
    payment_method_token: str = Field(min_length=1)
    discount_percent: Decimal | None = None


class OrderItemResponse(BaseModel):
    model_config = ConfigDict(frozen=True)

    product_id: str
    product_name: str
    quantity: int
    unit_price: Decimal


class OrderResponse(BaseModel):
    model_config = ConfigDict(frozen=True)

    order_id: UUID
    customer_id: str
    status: OrderStatus
    subtotal: Decimal
    tax: Decimal
    total: Decimal
    currency: str
    items: list[OrderItemResponse]
    created_at: datetime

    @classmethod
    def from_order(cls, order: Order, currency: str) -> OrderResponse:
        # Quantize money Decimals to two places. Some DB roundtrips
        # (notably SQLite) re-hydrate Decimal columns with trailing
        # zeros; the wire form must remain canonical regardless.
        return cls(
            order_id=order.id,
            customer_id=order.customer_id,
            status=order.status,
            subtotal=_q2(order.subtotal),
            tax=_q2(order.tax),
            total=_q2(order.total),
            currency=currency,
            items=[
                OrderItemResponse(
                    product_id=oi.product_id,
                    product_name=oi.product_name,
                    quantity=oi.quantity,
                    unit_price=_q2(oi.unit_price),
                )
                for oi in order.items
            ],
            created_at=order.created_at,
        )


_TWO_PLACES = Decimal("0.01")


def _q2(value: Decimal) -> Decimal:
    return value.quantize(_TWO_PLACES, rounding=ROUND_HALF_UP)


# --- Dependencies ---


def get_session() -> Iterator[Session]:
    """Per-request DB session.

    The production wiring (engine creation, factory caching) is done by
    the entry point in a later prompt via app.dependency_overrides. In
    tests, the same override mechanism wires a SQLite in-memory session.
    """
    raise NotImplementedError("get_session must be overridden by the app entry point or tests")


def get_session_token(
    authorization: Annotated[str | None, Header()] = None,
) -> str:
    if not authorization or not authorization.startswith("Bearer "):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="missing or invalid Authorization header",
        )
    return authorization.removeprefix("Bearer ")


SessionDep = Annotated[Session, Depends(get_session)]
TokenDep = Annotated[str, Depends(get_session_token)]


# --- Endpoints ---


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


# --- App factory ---


def create_app() -> FastAPI:
    app = FastAPI(title="Sales API", version="1.0")
    app.include_router(router)
    return app
