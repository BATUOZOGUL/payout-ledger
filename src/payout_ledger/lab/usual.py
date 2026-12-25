"""The usual way to write this: look first, then write.

Every function here works in a demonstration and passes a simple test. It is the comparison for the
lab and not used by the program. It is not made worse on purpose: there are no added delays.
"""

from collections.abc import Callable

from ..db import Connection

SCHEMA = """
drop schema if exists usual cascade;
create schema usual;
create table usual.invoice (
    id bigint generated always as identity primary key,
    number text not null, cents bigint not null, paid_cents bigint not null default 0
);
create table usual.payment (
    id bigint generated always as identity primary key,
    reference text not null, cents bigint not null, used_cents bigint not null default 0
);
create index on usual.payment (reference);
"""


def add_invoice(conn: Connection, number: str, cents: int) -> int:
    row = conn.execute(
        "insert into usual.invoice (number, cents) values (%s, %s) returning id", (number, cents)
    ).fetchone()
    assert row
    return int(row["id"])


def add_payment(conn: Connection, reference: str, cents: int) -> int:
    known = conn.execute(
        "select id from usual.payment where reference = %s", (reference,)
    ).fetchone()
    if known:
        return int(known["id"])
    row = conn.execute(
        "insert into usual.payment (reference, cents) values (%s, %s) returning id",
        (reference, cents),
    ).fetchone()
    assert row
    return int(row["id"])


def allocate(
    conn: Connection,
    payment_id: int,
    invoice_id: int,
    cents: int,
    send: Callable[[str], None] = lambda _: None,
) -> bool:
    payment = conn.execute("select * from usual.payment where id = %s", (payment_id,)).fetchone()
    invoice = conn.execute("select * from usual.invoice where id = %s", (invoice_id,)).fetchone()
    assert payment and invoice
    if payment["cents"] - payment["used_cents"] < cents:
        return False
    if invoice["cents"] - invoice["paid_cents"] < cents:
        return False
    conn.execute(
        "update usual.payment set used_cents = %s where id = %s",
        (payment["used_cents"] + cents, payment_id),
    )
    conn.execute(
        "update usual.invoice set paid_cents = %s where id = %s",
        (invoice["paid_cents"] + cents, invoice_id),
    )
    if invoice["paid_cents"] + cents == invoice["cents"]:
        send(invoice["number"])
    return True
