"""Entry point for the outbox-relay process.

Polls unpublished outbox events and XADDs them to Redis Streams, one
stream per aggregate type. Owns the Redis client for the process'
lifetime.
"""

from __future__ import annotations

import logging
import signal
import sys
from types import FrameType

import redis
from sqlmodel import Session

from sales.config import get_settings
from sales.db import create_engine_from_settings, make_session_factory
from sales.outbox_relay import publish_pending_events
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
    redis_client = redis.Redis.from_url(settings.redis_url)

    stop = False

    def request_stop(signum: int, frame: FrameType | None) -> None:
        nonlocal stop
        stop = True

    signal.signal(signal.SIGTERM, request_stop)
    signal.signal(signal.SIGINT, request_stop)

    def work(session: Session) -> object:
        return publish_pending_events(
            session,
            redis_client,
            settings.outbox_relay_batch_size,
        )

    try:
        run_polling_loop(
            name="outbox-relay",
            work_fn=work,
            session_scope_factory=session_factory,
            poll_interval_seconds=settings.outbox_relay_poll_interval_seconds,
            should_stop=lambda: stop,
        )
    finally:
        redis_client.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
