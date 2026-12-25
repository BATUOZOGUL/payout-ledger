"""Events for other systems.

An event is written in the transaction that caused it and sent afterwards by a worker, so a crash
can delay an event but never lose it. A crash after sending and before noting it sends the event
again: receivers must ignore an id they have already seen.
"""

from collections.abc import Callable
from typing import Any

from psycopg.types.json import Jsonb

from .db import Connection

type Send = Callable[[int, str, dict[str, Any]], None]

LEASE_SECONDS = 30
MAX_ATTEMPTS = 8


def emit(conn: Connection, topic: str, payload: dict[str, Any]) -> None:
    conn.execute("insert into outbox (topic, payload) values (%s, %s)", (topic, Jsonb(payload)))


def deliver_one(conn: Connection, send: Send, lease_seconds: float = LEASE_SECONDS) -> bool:
    """Send the next event that is due. False when there is none."""
    # The lease is committed before sending: no lock is held while the network is slow, and an
    # event whose worker died is picked up again when the lease runs out.
    event = conn.execute(
        """update outbox set attempts = attempts + 1,
                             next_attempt_at = now() + make_interval(secs => %s)
           where id = (select id from outbox
                       where delivered_at is null and failed_at is null and next_attempt_at <= now()
                       order by next_attempt_at, id limit 1 for update skip locked)
           returning id, topic, payload, attempts""",
        (lease_seconds,),
    ).fetchone()
    if not event:
        return False
    try:
        send(event["id"], event["topic"], event["payload"])
    except Exception as error:
        conn.execute(
            """update outbox set last_error = %s,
                      next_attempt_at = now() + make_interval(secs => %s),
                      failed_at = case when %s then now() end
               where id = %s""",
            (
                f"{type(error).__name__}: {error}"[:500],
                2 ** event["attempts"],
                event["attempts"] >= MAX_ATTEMPTS,
                event["id"],
            ),
        )
    else:
        conn.execute("update outbox set delivered_at = now() where id = %s", (event["id"],))
    return True
