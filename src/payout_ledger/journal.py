"""Double-entry bookkeeping: post entries, and correct them by posting the opposite."""

from datetime import date

from .db import Connection, Row

OPENING, BANK, RECEIVABLE, PROVIDER = "0500", "1000", "1100", "1200"
UNIDENTIFIED, UNASSIGNED_SALES = "2100", "2150"
FEES, REVENUE, REFUNDS = "4100", "8000", "8050"


def post(
    conn: Connection,
    source: str,
    occurred_on: date,
    actor: str,
    lines: list[tuple[str, int]],
    reverses: int | None = None,
) -> int:
    """Write one entry. The database refuses it at commit if the lines do not add up to zero."""
    row = conn.execute(
        """insert into journal_entry (source, occurred_on, actor, reverses)
           values (%s, %s, %s, %s) returning id""",
        (source, occurred_on, actor, reverses),
    ).fetchone()
    assert row
    kept = [(account, cents) for account, cents in lines if cents]
    conn.execute(
        """insert into journal_line (entry_id, account, cents)
           select %s, * from unnest(%s::text[], %s::bigint[])""",
        (row["id"], [account for account, _ in kept], [cents for _, cents in kept]),
    )
    return int(row["id"])


def reverse(conn: Connection, entry_id: int, actor: str) -> int:
    entry = conn.execute("select * from journal_entry where id = %s", (entry_id,)).fetchone()
    assert entry
    lines = conn.execute(
        "select account, cents from journal_line where entry_id = %s order by id", (entry_id,)
    ).fetchall()
    return post(
        conn,
        f"reversal:{entry['source']}",
        entry["occurred_on"],
        actor,
        [(line["account"], -line["cents"]) for line in lines],
        reverses=entry_id,
    )


def trial_balance(conn: Connection) -> list[Row]:
    return conn.execute(
        """select a.code, a.name, a.kind, coalesce(sum(l.cents), 0)::bigint as cents
           from account a left join journal_line l on l.account = a.code
           group by a.code order by a.code"""
    ).fetchall()
