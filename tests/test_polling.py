from __future__ import annotations

import time
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from unittest.mock import MagicMock

import pytest
from sqlmodel import Session

from sales.polling import run_polling_loop


@pytest.fixture
def session_factory() -> object:
    """Test double that yields a fresh MagicMock per call and tracks enter/exit."""

    class _SessionFactory:
        def __init__(self) -> None:
            self.sessions: list[MagicMock] = []
            self.enter_count = 0
            self.exit_count = 0

        @contextmanager
        def __call__(self) -> Iterator[Session]:
            session = MagicMock(spec=Session)
            self.sessions.append(session)
            self.enter_count += 1
            try:
                yield session
            finally:
                self.exit_count += 1

    return _SessionFactory()


@pytest.fixture
def stop_after() -> Callable[[int], tuple[list[int], Callable[[], bool]]]:
    """Return a factory that builds a (counter, should_stop) pair stopping after n calls."""

    def _make(n: int) -> tuple[list[int], Callable[[], bool]]:
        counter = [0]

        def should_stop() -> bool:
            return counter[0] >= n

        return counter, should_stop

    return _make


def test_polling_loop_calls_work_fn_until_should_stop_returns_true(
    session_factory: object,
    stop_after: Callable[[int], tuple[list[int], Callable[[], bool]]],
) -> None:
    counter, should_stop = stop_after(3)

    def work_fn(session: Session) -> None:
        counter[0] += 1

    run_polling_loop(
        name="test",
        work_fn=work_fn,
        session_scope_factory=session_factory,  # type: ignore[arg-type]
        poll_interval_seconds=0.001,
        should_stop=should_stop,
    )

    assert counter[0] == 3
    assert session_factory.enter_count == 3  # type: ignore[attr-defined]
    assert session_factory.exit_count == 3  # type: ignore[attr-defined]


def test_polling_loop_returns_immediately_if_should_stop_is_true_at_start(
    session_factory: object,
) -> None:
    call_count = [0]

    def work_fn(session: Session) -> None:
        call_count[0] += 1

    run_polling_loop(
        name="test",
        work_fn=work_fn,
        session_scope_factory=session_factory,  # type: ignore[arg-type]
        poll_interval_seconds=0.001,
        should_stop=lambda: True,
    )

    assert call_count[0] == 0
    assert session_factory.enter_count == 0  # type: ignore[attr-defined]


def test_polling_loop_continues_after_work_fn_exception(
    session_factory: object,
) -> None:
    counter = [0]

    def work_fn(session: Session) -> None:
        counter[0] += 1
        if counter[0] == 1:
            raise RuntimeError("simulated")

    def should_stop() -> bool:
        return counter[0] >= 2

    run_polling_loop(
        name="test",
        work_fn=work_fn,
        session_scope_factory=session_factory,  # type: ignore[arg-type]
        poll_interval_seconds=0.001,
        should_stop=should_stop,
    )

    assert counter[0] == 2
    assert session_factory.enter_count == 2  # type: ignore[attr-defined]
    assert session_factory.exit_count == 2  # type: ignore[attr-defined]


def test_polling_loop_passes_fresh_session_per_iteration(
    session_factory: object,
    stop_after: Callable[[int], tuple[list[int], Callable[[], bool]]],
) -> None:
    seen_sessions: list[Session] = []
    counter, should_stop = stop_after(3)

    def work_fn(session: Session) -> None:
        seen_sessions.append(session)
        counter[0] += 1

    run_polling_loop(
        name="test",
        work_fn=work_fn,
        session_scope_factory=session_factory,  # type: ignore[arg-type]
        poll_interval_seconds=0.001,
        should_stop=should_stop,
    )

    assert len(seen_sessions) == 3
    # All distinct session objects.
    assert len({id(s) for s in seen_sessions}) == 3


def test_polling_loop_respects_poll_interval(
    session_factory: object,
    stop_after: Callable[[int], tuple[list[int], Callable[[], bool]]],
) -> None:
    counter, should_stop = stop_after(3)

    def work_fn(session: Session) -> None:
        counter[0] += 1

    start = time.monotonic()
    run_polling_loop(
        name="test",
        work_fn=work_fn,
        session_scope_factory=session_factory,  # type: ignore[arg-type]
        poll_interval_seconds=0.05,
        should_stop=should_stop,
    )
    elapsed = time.monotonic() - start

    # Three iterations -> two sleeps of 0.05s between them; the last sleep is
    # skipped because should_stop becomes True before it. Allow generous
    # variance for CI.
    assert elapsed >= 0.09
