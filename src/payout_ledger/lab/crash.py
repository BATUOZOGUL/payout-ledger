"""The program that gets killed: `python -m payout_ledger.lab.crash usual|ledger URL`.

It pays prepared invoices one after another and tells another system about each. That other system
is a table written over a second connection, so it does not share a transaction with the work.
"""

import sys
from typing import Any

from .. import allocations, outbox
from ..allocations import Target
from ..db import Connection, connect
from . import usual


def receive(other: Connection, invoice: str) -> None:
    other.execute("insert into received (invoice) values (%s)", (invoice,))


def deliver(conn: Connection, other: Connection, lease_seconds: float = 30) -> bool:
    def send(_id: int, _topic: str, payload: dict[str, Any]) -> None:
        receive(other, payload["invoice"])

    return outbox.deliver_one(conn, send, lease_seconds)


def main() -> None:
    kind, url = sys.argv[1:]
    with connect(url) as conn, connect(url) as other:
        print("ready", flush=True)
        if kind == "usual":
            for row in conn.execute("select id, cents from usual.payment order by id").fetchall():
                usual.allocate(
                    conn, row["id"], row["id"], row["cents"], lambda n: receive(other, n)
                )
        else:
            for row in conn.execute("select id, cents from movement order by id").fetchall():
                with conn.transaction():
                    target = Target("invoice", row["id"], row["cents"])
                    allocations.allocate(conn, row["id"], [target], "lab")
                deliver(conn, other)
        print("done", flush=True)


if __name__ == "__main__":
    main()
