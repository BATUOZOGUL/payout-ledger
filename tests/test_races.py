"""Real connections that work against each other at the same time."""

import threading
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from datetime import date

from payout_ledger import (
    allocations,
    audit,
    invoices,
    matching,
    outbox,
    requests,
    samples,
    settlements,
    statements,
)
from payout_ledger.allocations import Target
from payout_ledger.db import Connection, connect, in_transaction, migrate
from payout_ledger.problems import Problem

DAY = date(2026, 3, 2)


def together(url: str, *work: Callable[[Connection], object]) -> list[object]:
    """Start everything at the same moment, each on its own connection."""
    barrier = threading.Barrier(len(work), timeout=30)

    def run(task: Callable[[Connection], object]) -> object:
        with connect(url) as conn:
            barrier.wait()
            return task(conn)

    with ThreadPoolExecutor(len(work)) as pool:
        return list(pool.map(run, work))


def test_matching_workers_share_the_work(url: str, conn: Connection) -> None:
    with conn.transaction():
        for n in range(1, 301):
            invoices.create(conn, f"F2026-{n:04d}", "Ada", 100, DAY, "t")
        lines = [(f"B{n}", 100, "Ada", f"F2026-{n:04d}") for n in range(1, 301)]
        statements.import_statement(conn, samples.camt("1", 0, lines), "t")
    results = together(url, *[lambda c: matching.run(c, batch=7)] * 4)
    assert sum(r["matched"] for r in results) == 300  # type: ignore[index]
    assert audit.differences(conn) == []


def test_two_payments_in_opposite_order_do_not_block_each_other(url: str, conn: Connection) -> None:
    """Each payment pays the same two invoices, named in the other order."""
    for n in range(1, 41, 2):
        with conn.transaction():
            for m in (n, n + 1):
                invoices.create(conn, f"F2026-{m:04d}", "Ada", 100, DAY, "t")
    with conn.transaction():
        lines = [(f"B{n}", 100, "Ada", "x") for n in range(1, 41)]
        statements.import_statement(conn, samples.camt("1", 0, lines), "t")

    def pay(first: int) -> Callable[[Connection], None]:
        def work(c: Connection) -> None:
            for n in range(1, 41, 2):
                pair = [Target("invoice", n, 50), Target("invoice", n + 1, 50)]
                targets = pair if first == 0 else pair[::-1]
                with c.transaction():  # no second attempt, so a deadlock fails the test
                    allocations.allocate(c, n + first, targets, "t")

        return work

    together(url, pay(0), pay(1))
    row = conn.execute("select count(*) as n from invoice where paid_cents = cents").fetchone()
    assert row and row["n"] == 40
    assert audit.differences(conn) == []


def test_a_correction_arrives_while_the_payout_is_matched(url: str, conn: Connection) -> None:
    for round in range(15):
        batch = f"PO-AAAA{round:04d}"
        with conn.transaction():
            invoices.create(conn, f"F2026-{round:04d}", "Ada", 1000, DAY, "t")
            first = samples.report(
                batch,
                [("sale", f"S{round}", f"F2026-{round:04d}", 1000), ("fee", f"C{round}", "", 30)],
            )
            settlements.import_report(conn, "cardco", first, "t")
            line = (f"B{round}", 970, "CardCo", batch)
            statements.import_statement(conn, samples.camt(str(round), round * 970, [line]), "t")
        corrected = samples.report(
            batch,
            [
                ("sale", f"S{round}", f"F2026-{round:04d}", 1000),
                ("fee", f"C{round}", "", 10),
                ("fee", f"D{round}", "", 20),
            ],
        )

        def correct(c: Connection, data: bytes = corrected) -> None:
            in_transaction(c, lambda: settlements.import_report(c, "cardco", data, "t"))

        together(url, correct, matching.run, matching.run)
        matching.run(conn)
        assert audit.differences(conn) == []
        open_lines = conn.execute(
            "select id, review_reason from movement where not void and allocated_cents <> cents"
        ).fetchall()
        assert open_lines == []


def test_one_key_used_by_eight_clients_does_the_work_once(url: str, conn: Connection) -> None:
    def book(c: Connection) -> object:
        def work() -> requests.Answer:
            return 201, {"id": invoices.create(c, "F2026-0001", "Ada", 100, DAY, "t")}

        return requests.once(c, "the-same-key", "the same request", work)

    results = together(url, *[book] * 8)
    assert [answer for answer, _ in results] == [(201, {"id": 1})] * 8  # type: ignore[misc]
    assert sorted(repeated for _, repeated in results) == [False] + [True] * 7  # type: ignore[misc]


def test_two_people_undo_the_same_allocation(url: str, conn: Connection) -> None:
    with conn.transaction():
        invoices.create(conn, "F2026-0001", "Ada", 100, DAY, "t")
        statements.import_statement(
            conn, samples.camt("1", 0, [("B1", 100, "Ada", "F2026-0001")]), "t"
        )
    matching.run(conn)

    def undo(c: Connection) -> bool:
        try:
            in_transaction(c, lambda: allocations.reverse(c, 1, "t"))
            return True
        except Problem:
            return False

    assert sorted(together(url, undo, undo)) == [False, True]  # type: ignore[type-var]
    assert audit.differences(conn) == []


def test_an_event_is_sent_once_by_many_workers_and_again_after_a_failure(
    url: str, conn: Connection
) -> None:
    for n in range(50):
        outbox.emit(conn, "invoice.paid", {"n": n})
    seen: list[int] = []

    def drain(c: Connection) -> None:
        while outbox.deliver_one(c, lambda id, topic, payload: seen.append(payload["n"])):
            pass

    together(url, *[drain] * 4)
    assert sorted(seen) == list(range(50))

    outbox.emit(conn, "invoice.paid", {"n": 99})

    def broken(*_: object) -> None:
        raise ConnectionError("the other side is down")

    assert outbox.deliver_one(conn, broken)
    assert not outbox.deliver_one(conn, broken), "it waits before trying again"
    conn.execute("update outbox set next_attempt_at = now()")
    drain(conn)
    assert seen[-1] == 99


def test_an_event_that_keeps_failing_is_set_aside(conn: Connection) -> None:
    outbox.emit(conn, "invoice.paid", {})

    def broken(*_: object) -> None:
        raise ConnectionError("no")

    while outbox.deliver_one(conn, broken):
        conn.execute("update outbox set next_attempt_at = now()")
    row = conn.execute("select attempts, failed_at, last_error from outbox").fetchone()
    assert row
    assert (row["attempts"], row["failed_at"] is not None) == (outbox.MAX_ATTEMPTS, True)
    assert row["last_error"] == "ConnectionError: no"


def test_migrations_can_start_together(url: str) -> None:
    assert together(url, *[migrate] * 4) == [[]] * 4
