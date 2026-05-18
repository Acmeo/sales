"""Entry point for the payment-handler process.

Polls PENDING payments and drives them to terminal state by calling
the payment gateway with each payment's idempotency key. Closes
PENDING orders left behind by place_order.
"""

from __future__ import annotations

import logging
import signal
import sys
from types import FrameType

from sqlmodel import Session

from sales.config import get_settings
from sales.db import create_engine_from_settings, make_session_factory
from sales.place_order.pending_payment import process_pending_payments_batch
from sales.polling import run_polling_loop


def main() -> int:
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
        stream=sys.stdout,
    )

    settings = get_settings()
    engine = create_engine_from_settings(settings)
    session_factory = make_session_factory(engine)

    stop = False

    def request_stop(signum: int, frame: FrameType | None) -> None:
        nonlocal stop
        stop = True

    signal.signal(signal.SIGTERM, request_stop)
    signal.signal(signal.SIGINT, request_stop)

    def work(session: Session) -> object:
        return process_pending_payments_batch(
            session,
            settings.payment_handler_batch_size,
        )

    run_polling_loop(
        name="payment-handler",
        work_fn=work,
        session_scope_factory=session_factory,
        poll_interval_seconds=settings.payment_handler_poll_interval_seconds,
        should_stop=lambda: stop,
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
