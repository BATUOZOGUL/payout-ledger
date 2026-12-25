"""The accidents. Each returns how often each implementation ended with wrong books."""

import random
import subprocess
import sys
import threading
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from contextlib import ExitStack, suppress
from dataclasses import dataclass, field
from datetime import date

from .. import allocations, audit, invoices, requests, samples, statements
from ..allocations import Target
from ..db import Connection, connect, in_transaction
from ..problems import Problem
from . import crash, usual

DAY = date(2026, 3, 2)
CENTS = 10_000


@dataclass
class Outcome:
    name: str
    question: str
    rounds: int
    usual_wrong: int
    ledger_wrong: int
    notes: dict[str, int] = field(default_factory=dict)


def _reset(url: str) -> None:
    """Start empty. The lab only runs on a database made for it."""
    with connect(url) as conn, conn.transaction():
        conn.execute("set local session_replication_role = replica")
        conn.execute(
            """truncate journal_entry, journal_line, invoice, settlement, bank_statement,
                        movement, allocation, request, outbox restart identity"""
        )
        conn.execute(usual.SCHEMA.encode())
        conn.execute("drop table if exists received")
        conn.execute("create table received (invoice text not null)")


def _prepare(url: str, bills: int, payments: int) -> None:
    """The same invoices and payments for both, all of the same amount."""
    with connect(url) as conn, conn.transaction():
        for n in range(1, bills + 1):
            usual.add_invoice(conn, f"F2026-{n:04d}", CENTS)
            invoices.create(conn, f"F2026-{n:04d}", "Ada", CENTS, DAY, "lab")
        for n in range(1, payments + 1):
            usual.add_payment(conn, f"B{n}", CENTS)
        lines = [(f"B{n}", CENTS, "Ada", "no reference") for n in range(1, payments + 1)]
        statements.import_statement(conn, samples.camt("1", 0, lines), "lab")


def _collide(
    url: str, rounds: int, actors: int, act: Callable[[Connection, int, int], None]
) -> None:
    """In every round all actors start at the same moment, each on its own connection."""
    barrier = threading.Barrier(actors, timeout=30)
    with ExitStack() as stack, ThreadPoolExecutor(actors) as pool:
        conns = [stack.enter_context(connect(url)) for _ in range(actors)]

        def run(actor: int) -> None:
            for number in range(1, rounds + 1):
                barrier.wait()
                act(conns[actor], number, actor)

        for future in [pool.submit(run, actor) for actor in range(actors)]:
            future.result()


def _count(conn: Connection, query: str) -> int:
    row = conn.execute(query.encode()).fetchone()
    assert row
    return int(row["n"])


def _ledger_damage(conn: Connection, query: str) -> int:
    """Wrong rows, plus every difference the audit finds."""
    return _count(conn, query) + len(audit.differences(conn))


def same_file_twice(url: str, rounds: int) -> Outcome:
    """Two uploads of the same bank line at the same moment."""
    _reset(url)

    def act_usual(conn: Connection, number: int, _: int) -> None:
        usual.add_payment(conn, f"B{number}", CENTS)

    def act_ledger(conn: Connection, number: int, _: int) -> None:
        opening = (number - 1) * CENTS
        xml = samples.camt(str(number), opening, [(f"B{number}", CENTS, "Ada", "x")])
        in_transaction(conn, lambda: statements.import_statement(conn, xml, "lab"))

    _collide(url, rounds, 2, act_usual)
    _collide(url, rounds, 2, act_ledger)
    with connect(url) as conn:
        repeated = """select count(*) as n from
                      (select from {} group by {} having count(*) > 1) x"""
        return Outcome(
            "same_file_twice",
            "The same bank line is uploaded twice at the same moment. Is it booked once?",
            rounds,
            _count(conn, repeated.format("usual.payment", "reference")),
            _ledger_damage(conn, repeated.format("movement", "source")),
        )


def two_people_one_payment(url: str, rounds: int) -> Outcome:
    """Two people use the same payment for two different invoices."""
    _reset(url)
    _prepare(url, bills=rounds * 2, payments=rounds)

    def act_usual(conn: Connection, number: int, actor: int) -> None:
        usual.allocate(conn, number, number * 2 - actor, CENTS)

    def act_ledger(conn: Connection, number: int, actor: int) -> None:
        targets = [Target("invoice", number * 2 - actor, CENTS)]
        with suppress(Problem):
            in_transaction(conn, lambda: allocations.allocate(conn, number, targets, "lab"))

    _collide(url, rounds, 2, act_usual)
    _collide(url, rounds, 2, act_ledger)
    with connect(url) as conn:
        both = """select count(*) as n from {0} a join {0} b on b.id = a.id + 1
                  where a.id % 2 = 1 and a.paid_cents > 0 and b.paid_cents > 0"""
        return Outcome(
            "two_people_one_payment",
            "Two people use one payment for two different invoices. Is the money spent once?",
            rounds,
            _count(conn, both.format("usual.invoice")),
            _ledger_damage(conn, both.format("invoice")),
        )


def lost_answer(url: str, rounds: int) -> Outcome:
    """The booking succeeds, the answer never arrives and the client sends the request again."""
    _reset(url)
    _prepare(url, bills=rounds, payments=rounds)
    half = CENTS // 2
    with connect(url) as conn:
        for number in range(1, rounds + 1):
            for _ in range(2):
                usual.allocate(conn, number, number, half)

                def work(number: int = number) -> requests.Answer:
                    target = Target("invoice", number, half)
                    return 201, {"ids": allocations.allocate(conn, number, [target], "lab")}

                requests.once(conn, f"request-{number}", f"allocate {number}", work)
        wrong = f"select count(*) as n from {{}} where paid_cents <> {half}"
        return Outcome(
            "lost_answer",
            "Half an invoice is paid, the answer gets lost and the client tries again. "
            "Is half still open?",
            rounds,
            _count(conn, wrong.format("usual.invoice")),
            _ledger_damage(conn, wrong.format("invoice")),
        )


def killed(url: str, rounds: int, seed: int = 7) -> Outcome:
    """The process is killed at a random moment, started again and left to finish its events."""
    chance = random.Random(seed)
    totals = {
        f"{kind}_{what}": 0 for kind in ("usual", "ledger") for what in ("half", "lost", "false")
    }
    totals["ledger_repeated"] = 0
    usual_wrong = ledger_wrong = 0
    bills = 400
    for _ in range(rounds):
        delay = chance.uniform(0.02, 0.35)
        for kind in ("usual", "ledger"):
            _reset(url)
            _prepare(url, bills, bills)
            _kill_after(kind, url, delay)
            damage = _after_crash(kind, url, totals)
            for what, count in damage.items():
                totals[f"{kind}_{what}"] += count
            if kind == "usual":
                usual_wrong += any(damage.values())
            else:
                ledger_wrong += any(damage.values())
    return Outcome(
        "killed",
        "The process is killed at a random moment. Is every booking whole, and does the other "
        "system know exactly which invoices are paid?",
        rounds,
        usual_wrong,
        ledger_wrong,
        totals,
    )


def _kill_after(kind: str, url: str, delay: float) -> None:
    child = subprocess.Popen(
        [sys.executable, "-m", "payout_ledger.lab.crash", kind, url], stdout=subprocess.PIPE
    )
    assert child.stdout
    try:
        assert child.stdout.readline().strip() == b"ready"
        threading.Event().wait(delay)
        if child.poll() is not None:
            raise RuntimeError("The process stopped before it was killed.")
    finally:
        child.kill()
        child.wait()
        child.stdout.close()


def _after_crash(kind: str, url: str, totals: dict[str, int]) -> dict[str, int]:
    """Half bookings, paid invoices nobody heard about and unpaid ones that were announced."""
    with connect(url) as conn, connect(url) as other:
        # The server may still be finishing the last statement of the process that is gone.
        while (
            _count(
                conn,
                """select count(*) as n from pg_stat_activity
               where datname = current_database() and backend_type = 'client backend'""",
            )
            > 2
        ):
            threading.Event().wait(0.01)
        if kind == "usual":
            half = _count(
                conn,
                """select count(*) as n from usual.payment p join usual.invoice i on i.id = p.id
                   where p.used_cents <> i.paid_cents""",
            )
        else:
            # Do not wait for the lease of the event that was being sent.
            conn.execute("update outbox set next_attempt_at = now()")
            while crash.deliver(conn, other):
                pass
            half = len(audit.differences(conn))
            totals["ledger_repeated"] += _count(
                conn, "select count(*) - count(distinct invoice) as n from received"
            )
        table = "usual.invoice" if kind == "usual" else "invoice"
        lost = _count(
            conn,
            f"""select count(*) as n from {table} where paid_cents = cents
                and number not in (select invoice from received)""",
        )
        false = _count(
            conn,
            f"""select count(*) as n from {table} where paid_cents < cents
                and number in (select invoice from received)""",
        )
        return {"half": half, "lost": lost, "false": false}
