"""Shared polling loop for Sales worker processes.

The three Sales workers (payment_handler, outbox_relay,
shipping_dispatcher) all share the same loop structure: open a session,
run a batch, sleep, repeat -- exit cleanly when SIGTERM or SIGINT
arrives.

This module exposes that loop as a free function. Signal handling is
the caller's responsibility (the main wires SIGTERM/SIGINT to a flag
and passes a should_stop callable). This keeps the loop testable
without involving real signals.
"""

from __future__ import annotations

import logging
import time
from collections.abc import Callable
from contextlib import AbstractContextManager
from typing import Any

from sqlmodel import Session

log = logging.getLogger(__name__)


def run_polling_loop(
    *,
    name: str,
    work_fn: Callable[[Session], Any],
    session_scope_factory: Callable[[], AbstractContextManager[Session]],
    poll_interval_seconds: float,
    should_stop: Callable[[], bool],
) -> None:
    """Run work_fn in a loop until should_stop() returns True.

    A fresh session is opened per iteration via session_scope_factory().
    Exceptions in work_fn are logged and the loop continues; the next
    iteration tries again. The function returns when should_stop()
    returns True (after the current iteration completes or before the
    next sleep).
    """
    log.info("%s: starting polling loop", name)
    while not should_stop():
        try:
            with session_scope_factory() as session:
                work_fn(session)
        except Exception:
            log.exception("%s: error in batch; will retry next iteration", name)
        if should_stop():
            break
        time.sleep(poll_interval_seconds)
    log.info("%s: polling loop stopped", name)
