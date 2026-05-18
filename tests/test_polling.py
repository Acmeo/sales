from __future__ import annotations

import time
from collections.abc import Iterator
from contextlib import contextmanager
from typing import Any
from unittest.mock import MagicMock

from sqlmodel import Session

from sales.polling import run_polling_loop


class _SessionFactory:
    """Test double that yields a fresh MagicMock per call and tracks enter/exit."""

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


def _stop_after(n: int) -> tuple[list[int], Any]:
    """Returns (counter_list, should_stop_callable) that stops after n calls to work_fn."""
    counter = [0]

    def should_stop() -> bool:
        return counter[0] >= n

    return counter, should_stop


def test_polling_loop_calls_work_fn_until_should_stop_returns_true() -> None:
    factory = _SessionFactory()
    counter, should_stop = _stop_after(3)

    def work_fn(session: Session) -> None:
        counter[0] += 1

    run_polling_loop(
        name="test",
        work_fn=work_fn,
        session_scope_factory=factory,
        poll_interval_seconds=0.001,
        should_stop=should_stop,
    )

    assert counter[0] == 3
    assert factory.enter_count == 3
    assert factory.exit_count == 3


def test_polling_loop_returns_immediately_if_should_stop_is_true_at_start() -> None:
    factory = _SessionFactory()
    call_count = [0]

    def work_fn(session: Session) -> None:
        call_count[0] += 1

    run_polling_loop(
        name="test",
        work_fn=work_fn,
        session_scope_factory=factory,
        poll_interval_seconds=0.001,
        should_stop=lambda: True,
    )

    assert call_count[0] == 0
    assert factory.enter_count == 0


def test_polling_loop_continues_after_work_fn_exception() -> None:
    factory = _SessionFactory()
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
        session_scope_factory=factory,
        poll_interval_seconds=0.001,
        should_stop=should_stop,
    )

    assert counter[0] == 2
    assert factory.enter_count == 2
    assert factory.exit_count == 2


def test_polling_loop_passes_fresh_session_per_iteration() -> None:
    factory = _SessionFactory()
    seen_sessions: list[Session] = []
    counter, should_stop = _stop_after(3)

    def work_fn(session: Session) -> None:
        seen_sessions.append(session)
        counter[0] += 1

    run_polling_loop(
        name="test",
        work_fn=work_fn,
        session_scope_factory=factory,
        poll_interval_seconds=0.001,
        should_stop=should_stop,
    )

    assert len(seen_sessions) == 3
    # All distinct session objects.
    assert len({id(s) for s in seen_sessions}) == 3


def test_polling_loop_respects_poll_interval() -> None:
    factory = _SessionFactory()
    counter, should_stop = _stop_after(3)

    def work_fn(session: Session) -> None:
        counter[0] += 1

    start = time.monotonic()
    run_polling_loop(
        name="test",
        work_fn=work_fn,
        session_scope_factory=factory,
        poll_interval_seconds=0.05,
        should_stop=should_stop,
    )
    elapsed = time.monotonic() - start

    # Three iterations -> two sleeps of 0.05s between them; the last sleep is
    # skipped because should_stop becomes True before it. Allow generous
    # variance for CI.
    assert elapsed >= 0.09
