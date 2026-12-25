"""Recompute every balance from the rows underneath and compare.

The rest of the program never calls this to decide something. It exists to prove the rest right,
in the tests, in the failure lab and on the screen of the person who closes the month.
"""

from dataclasses import dataclass

from .db import Connection


@dataclass(frozen=True)
class Check:
    name: str
    expected: int
    actual: int

    @property
    def ok(self) -> bool:
        return self.expected == self.actual


# Each query gives what the books say and what the underlying rows say.
_CHECKS = {
    "The journal adds up to zero": """
        select 0 as expected, coalesce(sum(cents), 0) as actual from journal_line""",
    "Bank account equals the last statement": """
        select (select coalesce(sum(closing_cents), 0) from (
                    select distinct on (iban) closing_cents from bank_statement
                    order by iban, id desc) last) as expected,
               (select coalesce(sum(cents), 0) from journal_line
                where account = '1000') as actual""",
    "Money to identify equals the open bank lines": """
        select (select coalesce(-sum(cents - allocated_cents), 0) from movement
                where kind = 'bank' and not void) as expected,
               (select coalesce(sum(cents), 0) from journal_line
                where account = '2100') as actual""",
    "Sales to assign equal the open card sales": """
        select (select coalesce(-sum(cents - allocated_cents), 0) from movement
                where kind = 'card_sale' and not void) as expected,
               (select coalesce(sum(cents), 0) from journal_line
                where account = '2150') as actual""",
    "Receivable equals the open invoices": """
        select (select coalesce(sum(cents - paid_cents), 0) from invoice) as expected,
               (select coalesce(sum(cents), 0) from journal_line
                where account = '1100') as actual""",
    "Owed by the provider equals the open payouts": """
        select (select coalesce(sum(payout_cents - received_cents), 0) from settlement
                where superseded_at is null) as expected,
               (select coalesce(sum(cents), 0) from journal_line
                where account = '1200') as actual""",
    "Rows whose counter differs from their allocations": """
        select 0 as expected,
               (select count(*) from movement m where allocated_cents <> (
                    select coalesce(sum(cents), 0) from allocation where movement_id = m.id))
             + (select count(*) from invoice i where paid_cents <> (
                    select coalesce(sum(cents), 0) from allocation where invoice_id = i.id))
             + (select count(*) from settlement s where received_cents <> (
                    select coalesce(sum(cents), 0) from allocation where settlement_id = s.id))
               as actual""",
}


def run(conn: Connection) -> list[Check]:
    checks = []
    # One snapshot for all queries, so bookings in the meantime can not look like a difference.
    with conn.transaction():
        conn.execute("set transaction isolation level repeatable read, read only")
        for name, query in _CHECKS.items():
            row = conn.execute(query.encode()).fetchone()
            assert row
            checks.append(Check(name, int(row["expected"]), int(row["actual"])))
    return checks


def differences(conn: Connection) -> list[Check]:
    return [check for check in run(conn) if not check.ok]
