"""The story from start to finish: a card payout, bank transfers and everything unclear."""

from datetime import date

import psycopg
import pytest

from payout_ledger import allocations, invoices, journal, matching, samples, settlements, statements
from payout_ledger.allocations import Target
from payout_ledger.db import Connection
from payout_ledger.problems import Conflict, Problem

DAY = date(2026, 3, 2)
SALES = [
    ("sale", "S1", "F2026-0001", 12000),
    ("sale", "S2", "F2026-0002", 8000),
    ("refund", "R1", "F2026-0001", 2000),
    ("fee", "C1", "", 300),
]


def balances(conn: Connection) -> dict[str, int]:
    return {row["code"]: row["cents"] for row in journal.trial_balance(conn) if row["cents"]}


def bill(conn: Connection, number: str, cents: int, customer: str = "Ada Fietsen") -> int:
    with conn.transaction():
        return invoices.create(conn, number, customer, cents, DAY, "test")


def bank(conn: Connection, statement: str, opening: int, *lines: samples.BankLine) -> None:
    with conn.transaction():
        statements.import_statement(conn, samples.camt(statement, opening, lines), "test")


def provider(conn: Connection, lines: list[samples.ReportLine]) -> tuple[int, bool]:
    with conn.transaction():
        data = samples.report("PO-AAAA0001", lines)
        return settlements.import_report(conn, "cardco", data, "test")


def reasons(conn: Connection) -> list[str]:
    rows = conn.execute(
        "select review_reason as r from movement where review_reason is not null order by id"
    )
    return [row["r"] for row in rows]


def test_a_payout_is_explained_to_the_cent(conn: Connection) -> None:
    bill(conn, "F2026-0001", 12000)
    bill(conn, "F2026-0002", 8000)
    provider(conn, SALES)
    bank(conn, "1", 0, ("B1", 17700, "CardCo", "Payout PO-AAAA0001"))
    assert matching.run(conn) == {"matched": 3, "review": 0}
    # Two sales of 120 and 80, a refund of 20 and a fee of 3: 177 on the bank, nothing left over.
    assert balances(conn) == {"1000": 17700, "4100": 300, "8000": -20000, "8050": 2000}


def test_the_same_report_again_changes_nothing(conn: Connection) -> None:
    bill(conn, "F2026-0001", 12000)
    bill(conn, "F2026-0002", 8000)
    first, new = provider(conn, SALES)
    before = balances(conn)
    assert new
    assert provider(conn, SALES) == (first, False)
    assert balances(conn) == before


def test_one_cent_of_difference_goes_to_a_person(conn: Connection) -> None:
    provider(conn, SALES)
    bank(conn, "1", 0, ("B1", 17699, "CardCo", "PO-AAAA0001"))
    matching.run(conn)
    assert reasons(conn) == ["unknown_reference", "unknown_reference", "amount_differs"]


def test_a_corrected_report_replaces_the_first_after_it_was_paid(conn: Connection) -> None:
    bill(conn, "F2026-0001", 12000)
    bill(conn, "F2026-0002", 8000)
    provider(conn, SALES)
    bank(conn, "1", 0, ("B1", 17700, "CardCo", "PO-AAAA0001"))
    matching.run(conn)

    # The fee was split: 2.00 plus 1.00. The payout stays the same.
    corrected = [*SALES[:3], ("fee", "C1", "", 200), ("fee", "C2", "", 100)]
    provider(conn, corrected)
    assert balances(conn)["2100"] == -17700, "the bank money is waiting again"
    matching.run(conn)
    assert balances(conn) == {"1000": 17700, "4100": 300, "8000": -20000, "8050": 2000}

    # The first version arrives once more, late. It must not come back.
    _, new = provider(conn, SALES)
    assert not new
    versions = conn.execute("select version, superseded_at is null as live from settlement")
    assert [(v["version"], v["live"]) for v in versions] == [(1, False), (2, True)]


def test_one_transfer_can_pay_several_invoices(conn: Connection) -> None:
    for number, cents in [("F2026-0001", 1000), ("F2026-0002", 2000), ("F2026-0003", 3000)]:
        bill(conn, number, cents)
    bank(conn, "1", 0, ("B1", 6000, "Ada", "f2026-0001, F2026 0002 en F 2026-0003"))
    assert matching.run(conn) == {"matched": 1, "review": 0}
    assert balances(conn)["1000"] == 6000
    assert "1100" not in balances(conn)


def test_parts_of_an_invoice_and_then_too_much(conn: Connection) -> None:
    bill(conn, "F2026-0001", 1000)
    bank(
        conn,
        "1",
        0,
        ("B1", 400, "Ada", "F2026-0001"),
        ("B2", 600, "Ada", "F2026-0001"),
        ("B3", 600, "Ada", "F2026-0001"),
    )
    assert matching.run(conn) == {"matched": 2, "review": 1}
    assert reasons(conn) == ["already_paid"]
    assert balances(conn)["2100"] == -600


def test_an_equal_amount_is_a_hint_and_never_a_match(conn: Connection) -> None:
    bill(conn, "F2026-0001", 1000)
    bank(conn, "1", 0, ("B1", 1000, "Ada Fietsen", "thanks for the bike"))
    assert matching.run(conn) == {"matched": 0, "review": 1}
    movement = conn.execute("select * from movement").fetchone()
    assert movement
    hint = matching.suggestions(conn, movement)[0]
    assert (hint["number"], hint["named"], hint["same_amount"], hint["same_party"]) == (
        "F2026-0001",
        False,
        True,
        True,
    )


def test_a_person_allocates_and_changes_their_mind(conn: Connection) -> None:
    invoice = bill(conn, "F2026-0001", 1000)
    bank(conn, "1", 0, ("B1", 1500, "Ada", "bike"))
    matching.run(conn)
    with conn.transaction():
        [first] = allocations.allocate(conn, 1, [Target("invoice", invoice, 1000)], "bo")
    assert balances(conn)["2100"] == -500
    assert reasons(conn) == ["remainder"]
    with conn.transaction():
        allocations.reverse(conn, first, "bo")
    assert balances(conn) == {"1000": 1500, "1100": 1000, "2100": -1500, "8000": -1000}
    with pytest.raises(Conflict, match="reversed before"), conn.transaction():
        allocations.reverse(conn, first, "bo")
    topics = [row["topic"] for row in conn.execute("select topic from outbox order by id")]
    assert topics == ["invoice.paid", "invoice.reopened"]


@pytest.mark.parametrize("cents", [1001, 1501, -1])
def test_an_amount_that_does_not_fit_leaves_no_trace(conn: Connection, cents: int) -> None:
    invoice = bill(conn, "F2026-0001", 1000)
    bank(conn, "1", 0, ("B1", 1500, "Ada", "bike"))
    before = balances(conn)
    with pytest.raises(Conflict), conn.transaction():
        allocations.allocate(conn, 1, [Target("invoice", invoice, cents)], "bo")
    assert balances(conn) == before


def test_a_missing_statement_is_noticed(conn: Connection) -> None:
    bank(conn, "1", 5000, ("B1", 100, "Ada", "x"))
    with pytest.raises(Conflict, match=r"closed at 51\.00 and this one opens at 60\.00"):
        bank(conn, "3", 6000, ("B2", 100, "Ada", "x"))
    assert balances(conn)["1000"] == 5100


def test_a_damaged_statement_is_refused(conn: Connection) -> None:
    data = samples.camt("1", 0, [("B1", 100, "Ada", "x")]).replace(b">1.00<", b">2.00<", 1)
    with pytest.raises(Problem, match="incomplete or damaged"), conn.transaction():
        statements.import_statement(conn, data, "test")


def test_a_statement_can_not_read_files_from_the_server(conn: Connection) -> None:
    attack = b'<!DOCTYPE a [<!ENTITY x SYSTEM "file:///etc/passwd">]><a>&x;</a>'
    with pytest.raises(Problem, match="not a safe XML file"):
        statements.import_statement(conn, attack, "test")


@pytest.mark.parametrize(
    "statement",
    [
        "update journal_line set cents = cents + 1",
        "delete from journal_line",
        "truncate journal_line",
        "update journal_entry set occurred_on = '2020-01-01'",
        "delete from allocation",
        "insert into journal_line (entry_id, account, cents) values (1, '1000', 5)",
        "insert into journal_line (entry_id, account, cents) values (1,'1000',5), (1,'8000',-5)",
        "insert into journal_entry (source, occurred_on, actor) values ('x', '2026-01-01', 'x')",
        """with e as (insert into journal_entry (source, occurred_on, actor)
                      values ('x', '2026-01-01', 'x') returning id)
           insert into journal_line (entry_id, account, cents)
           select id, '1000', 5 from e union all select id, '8000', -4 from e""",
        "update invoice set paid_cents = cents + 1",
    ],
)
def test_the_database_itself_refuses_bad_books(conn: Connection, statement: str) -> None:
    invoice = bill(conn, "F2026-0001", 1000)
    bank(conn, "1", 0, ("B1", 1000, "Ada", "F2026-0001"))
    matching.run(conn)
    assert invoice
    with pytest.raises(psycopg.errors.IntegrityError):
        conn.execute(statement.encode())
