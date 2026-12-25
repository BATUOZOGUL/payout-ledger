from datetime import date

import psycopg

from . import journal
from .db import Connection
from .problems import Conflict, Problem


def create(
    conn: Connection, number: str, customer: str, cents: int, issued_on: date, actor: str
) -> int:
    try:
        with conn.transaction():
            row = conn.execute(
                """insert into invoice (number, customer, cents, issued_on)
                   values (%s, %s, %s, %s) returning id""",
                (number, customer, cents, issued_on),
            ).fetchone()
    except psycopg.errors.UniqueViolation as error:
        raise Conflict("invoice_exists", f"Invoice {number} already exists.") from error
    except psycopg.errors.CheckViolation as error:
        raise Problem(
            "invalid_invoice", "The number must look like F2026-0001 and the amount be positive."
        ) from error
    assert row
    journal.post(
        conn,
        f"invoice:{number}",
        issued_on,
        actor,
        [(journal.RECEIVABLE, cents), (journal.REVENUE, -cents)],
    )
    return int(row["id"])
