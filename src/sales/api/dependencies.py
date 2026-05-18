"""FastAPI dependencies for the Sales HTTP API.

`get_session` is a stub that the app entry point (or tests) must
override via `app.dependency_overrides`. `get_session_token` parses
the Authorization header.
"""

from __future__ import annotations

from collections.abc import Iterator
from typing import Annotated

from fastapi import Depends, Header, HTTPException, status
from sqlmodel import Session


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
