"""Make a request safe to repeat.

The answer is stored in the transaction that does the work. Either both exist or neither does, so a
client that never got its answer can send the same request again and receive the first answer.
"""

import hashlib
import json
from collections.abc import Callable
from typing import Any

from psycopg.types.json import Jsonb

from .db import Connection, in_transaction
from .problems import Conflict, Problem

type Answer = tuple[int, dict[str, Any]]


def fingerprint(*parts: str | bytes) -> str:
    digest = hashlib.sha256()
    for part in parts:
        data = part.encode() if isinstance(part, str) else part
        digest.update(len(data).to_bytes(8, "big") + data)
    return digest.hexdigest()


def once(
    conn: Connection, key: str, request: str, work: Callable[[], Answer]
) -> tuple[Answer, bool]:
    """Do the work unless this key was used before. Returns the answer, and whether it is a repeat.

    A problem rolls everything back, the key included: a refused request changed nothing and may
    succeed later.
    """
    if not 8 <= len(key) <= 200:
        raise Problem("invalid_key", "An idempotency key has 8 to 200 characters.")

    def attempt() -> tuple[Answer, bool]:
        # A second request with this key waits here until the first one commits or rolls back.
        claimed = conn.execute(
            "insert into request (key, fingerprint) values (%s, %s) on conflict do nothing",
            (key, request),
        )
        if claimed.rowcount == 0:
            stored = conn.execute("select * from request where key = %s", (key,)).fetchone()
            assert stored
            if stored["fingerprint"] != request:
                raise Conflict("key_reused", "This idempotency key belongs to a different request.")
            return (stored["status"], stored["body"]), True
        status, body = work()
        body = json.loads(json.dumps(body, default=str))
        conn.execute(
            "update request set status = %s, body = %s where key = %s", (status, Jsonb(body), key)
        )
        return (status, body), False

    return in_transaction(conn, attempt)
