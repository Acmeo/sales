"""HTTP frontend for Sales.

The package exposes `create_app()` for the entry point and re-exports
`get_session` and `router` so that other modules can keep importing
them as `from sales.api import ...` without depending on the internal
layout.

The loop/server entry point (uvicorn invocation, signal handling,
docker entrypoint) lives in sales.processes.sales_api; tests wire the
session dependency directly via app.dependency_overrides.
"""

from __future__ import annotations

from fastapi import FastAPI

from sales.api.dependencies import (
    SessionDep,
    TokenDep,
    get_session,
    get_session_token,
)
from sales.api.router import router

__all__ = [
    "SessionDep",
    "TokenDep",
    "create_app",
    "get_session",
    "get_session_token",
    "router",
]


def create_app() -> FastAPI:
    app = FastAPI(title="Sales API", version="1.0")
    app.include_router(router)
    return app
