"""Random histories: hypothesis invents steps in any order and tries to unbalance the books."""

from datetime import date

import pytest
from hypothesis import HealthCheck, settings
from hypothesis import strategies as st
from hypothesis.stateful import (
    RuleBasedStateMachine,
    initialize,
    invariant,
    precondition,
    rule,
    run_state_machine_as_test,
)

from payout_ledger import allocations, audit, invoices, matching, samples, settlements, statements
from payout_ledger.allocations import Target
from payout_ledger.db import Connection, connect
from payout_ledger.problems import Problem

from .conftest import empty

DAY = date(2026, 3, 2)
NUMBERS = [f"F2026-{n:04d}" for n in range(1, 6)]
BATCHES = [f"PO-AAAA000{n}" for n in range(1, 4)]
TEXTS = st.sampled_from([*NUMBERS, *BATCHES, f"{NUMBERS[0]} {NUMBERS[1]}", "thanks", "F2026-9999"])
AMOUNTS = st.integers(1, 400)


class Books(RuleBasedStateMachine):
    conn: Connection

    def __init__(self) -> None:
        super().__init__()
        self.bank = 0
        self.statements: list[bytes] = []
        self.reports: list[bytes] = []
        self.lines = 0

    @initialize()
    def start(self) -> None:
        empty(self.conn)

    def attempt(self, work) -> None:
        """A refusal is fine. The invariant then checks that it left nothing behind."""
        try:
            with self.conn.transaction():
                work()
        except Problem:
            pass

    @rule(number=st.sampled_from(NUMBERS), cents=AMOUNTS)
    def bill(self, number: str, cents: int) -> None:
        self.attempt(lambda: invoices.create(self.conn, number, "Ada", cents, DAY, "t"))

    @rule(lines=st.lists(st.tuples(st.integers(-400, 400).filter(bool), TEXTS), max_size=3))
    def statement(self, lines: list[tuple[int, str]]) -> None:
        rows = []
        for cents, text in lines:
            self.lines += 1
            rows.append((f"B{self.lines}", cents, "Ada", text))
        data = samples.camt(str(len(self.statements) + 1), self.bank, rows)
        self.statements.append(data)
        self.bank += sum(cents for cents, _ in lines)
        with self.conn.transaction():
            statements.import_statement(self.conn, data, "t")

    @precondition(lambda self: self.statements)
    @rule(data=st.data())
    def statement_again(self, data) -> None:
        xml = data.draw(st.sampled_from(self.statements))
        with self.conn.transaction():
            assert statements.import_statement(self.conn, xml, "t")[1] is False

    @rule(
        batch=st.sampled_from(BATCHES),
        sales=st.lists(st.tuples(st.sampled_from(NUMBERS), AMOUNTS), max_size=3),
        refund=st.integers(0, 300),
        fee=st.integers(0, 20),
    )
    def report(self, batch: str, sales, refund: int, fee: int) -> None:
        """A new batch number is a first report, a known one is a correction."""
        lines = [("sale", f"{batch}-{n}", inv, cents) for n, (inv, cents) in enumerate(sales)]
        lines += [("refund", f"{batch}-r", "", refund)] if refund else []
        lines += [("fee", f"{batch}-f", "", fee)] if fee else []
        if lines:
            data = samples.report(batch, lines)
            self.reports.append(data)
            self.attempt(lambda: settlements.import_report(self.conn, "cardco", data, "t"))

    @precondition(lambda self: self.reports)
    @rule(data=st.data())
    def report_again(self, data) -> None:
        report = data.draw(st.sampled_from(self.reports))
        self.attempt(lambda: settlements.import_report(self.conn, "cardco", report, "t"))

    @rule()
    def match(self) -> None:
        matching.run(self.conn)

    @rule(
        movement=st.integers(1, 12),
        kind=st.sampled_from(["invoice", "settlement"]),
        into=st.integers(1, 6),
        cents=st.integers(-400, 400),
    )
    def allocate(self, movement: int, kind, into: int, cents: int) -> None:
        targets = [Target(kind, into, cents)]
        self.attempt(lambda: allocations.allocate(self.conn, movement, targets, "t"))

    @rule(allocation=st.integers(1, 15))
    def reverse(self, allocation: int) -> None:
        self.attempt(lambda: allocations.reverse(self.conn, allocation, "t"))

    @invariant()
    def books_are_right(self) -> None:
        assert audit.differences(self.conn) == []

    @invariant()
    def bank_is_what_the_bank_says(self) -> None:
        row = self.conn.execute(
            "select coalesce(sum(cents), 0) as cents from journal_line where account = '1000'"
        ).fetchone()
        assert row and row["cents"] == self.bank

    @invariant()
    def nothing_open_is_forgotten(self) -> None:
        """Money that is not explained is always waiting for the matcher or for a person."""
        row = self.conn.execute(
            """select count(*) as n from movement
               where not void and allocated_cents <> cents
                 and examined_at is not null and review_reason is null"""
        ).fetchone()
        assert row and row["n"] == 0


@pytest.mark.parametrize("part", range(4))
def test_no_history_unbalances_the_books(url: str, part: int) -> None:
    with connect(url) as conn:
        machine = type(f"Books{part}", (Books,), {"conn": conn})
        run_state_machine_as_test(
            machine,
            settings=settings(
                max_examples=40,
                stateful_step_count=25,
                deadline=None,
                database=None,
                suppress_health_check=list(HealthCheck),
            ),
        )
