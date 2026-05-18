"""Entry point for the sales-api process.

Starts uvicorn serving the FastAPI app from sales.api.create_app(),
wiring the DB session dependency to the production session_scope
via app.dependency_overrides.
"""

from __future__ import annotations

import logging
import sys
from collections.abc import Iterator

import uvicorn
from sqlmodel import Session

from sales.api import create_app, get_session
from sales.config import get_settings
from sales.db import create_engine_from_settings, make_session_factory, session_scope


def main() -> int:
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
        stream=sys.stdout,
    )

    settings = get_settings()
    engine = create_engine_from_settings(settings)
    session_factory = make_session_factory(engine)

    app = create_app()

    def production_get_session() -> Iterator[Session]:
        with session_scope(session_factory) as session:
            yield session

    app.dependency_overrides[get_session] = production_get_session

    uvicorn.run(
        app,
        host=settings.sales_api_host,
        port=settings.sales_api_port,
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
