"""The background process: match what came in and tell other systems what was paid."""

import signal
import threading
from typing import Any

import httpx

from . import matching, outbox
from .db import connect


def webhook(client: httpx.Client, url: str) -> outbox.Send:
    def send(event_id: int, topic: str, payload: dict[str, Any]) -> None:
        client.post(
            url, json={"id": event_id, "topic": topic, **payload}, follow_redirects=False
        ).raise_for_status()

    return send


def run(url: str | None = None, webhook_url: str | None = None, pause: float = 1.0) -> None:
    """Work until asked to stop. The current transaction is always finished first."""
    stop = threading.Event()
    for name in (signal.SIGINT, signal.SIGTERM):
        signal.signal(name, lambda *_: stop.set())
    with connect(url) as conn, httpx.Client(timeout=10) as client:
        send = webhook(client, webhook_url) if webhook_url else None
        while not stop.is_set():
            matching.run(conn)
            while send and not stop.is_set() and outbox.deliver_one(conn, send):
                pass
            stop.wait(pause)
