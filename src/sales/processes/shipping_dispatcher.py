"""Entry point for the shipping-dispatcher process.

Polls CONFIRMED orders without shipping arranged and asks the external
carrier to arrange shipping, persisting the tracking number and emitting
ShippingArranged to the outbox.
"""

from __future__ import annotations

import logging
import signal
import sys
from types import FrameType

from sqlmodel import Session

from sales.config import get_settings
from sales.db import create_engine_from_settings, make_session_factory
from sales.place_order.shipping import process_pending_shipments_batch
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
        return process_pending_shipments_batch(
            session,
            settings.shipping_dispatcher_batch_size,
        )

    run_polling_loop(
        name="shipping-dispatcher",
        work_fn=work,
        session_scope_factory=session_factory,
        poll_interval_seconds=settings.shipping_dispatcher_poll_interval_seconds,
        should_stop=lambda: stop,
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
