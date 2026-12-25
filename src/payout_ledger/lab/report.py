"""Run the lab on databases of its own, print the outcome and keep it as JSON."""

import json
import os
import platform
import threading
import time
from collections.abc import Iterator
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from dataclasses import asdict
from datetime import date
from pathlib import Path
from typing import Any

import psycopg
from psycopg import sql
from psycopg.conninfo import make_conninfo

from .. import audit, invoices, matching, samples, statements
from ..db import connect, migrate
from . import accidents
from .accidents import Outcome

DAY = date(2026, 3, 2)


@contextmanager
def scratch(server: str, name: str) -> Iterator[str]:
    """A new database that is dropped afterwards. An existing one is never touched."""
    name = f"payout_ledger_lab_{os.getpid()}_{name}"
    with psycopg.connect(server, autocommit=True) as admin:
        admin.execute(sql.SQL("create database {}").format(sql.Identifier(name)))
        try:
            url = make_conninfo(server, dbname=name)
            with connect(url) as conn:
                migrate(conn)
            yield url
        finally:
            admin.execute(sql.SQL("drop database {} with (force)").format(sql.Identifier(name)))


def _kills(server: str, rounds: int, parts: int = 4) -> Outcome:
    """Killing takes long, so it happens on four databases at once."""

    def part(number: int) -> Outcome:
        with scratch(server, f"kill{number}") as url:
            return accidents.killed(url, rounds // parts, seed=number)

    with ThreadPoolExecutor(parts) as pool:
        first, *others = pool.map(part, range(parts))
    for other in others:
        first.rounds += other.rounds
        first.usual_wrong += other.usual_wrong
        first.ledger_wrong += other.ledger_wrong
        for name, count in other.notes.items():
            first.notes[name] += count
    return first


def _speed(server: str, lines: int, workers: int) -> dict[str, Any]:
    """Import and match bank lines that each name their invoice."""
    with scratch(server, "speed") as url:
        numbers = [f"F{2000 + n // 9999}-{n % 9999 + 1:04d}" for n in range(lines)]
        with connect(url) as conn:
            with conn.transaction():
                for number in numbers:
                    invoices.create(conn, number, "Ada", 100, DAY, "lab")
            rows = [(f"B{n}", 100, "Ada", number) for n, number in enumerate(numbers)]
            xml = samples.camt("1", 0, rows)
            start = time.perf_counter()
            with conn.transaction():
                statements.import_statement(conn, xml, "lab")
            imported = time.perf_counter() - start

            def work() -> None:
                with connect(url) as own:
                    matching.run(own)

            threads = [threading.Thread(target=work) for _ in range(workers)]
            start = time.perf_counter()
            for thread in threads:
                thread.start()
            for thread in threads:
                thread.join()
            matched = time.perf_counter() - start
            row = conn.execute(
                "select count(*) as n from movement where allocated_cents = cents"
            ).fetchone()
            assert row and row["n"] == lines and not audit.differences(conn)
    return {
        "workers": workers,
        "lines": lines,
        "imported_per_second": round(lines / imported),
        "matched_per_second": round(lines / matched),
    }


def run(server: str, rounds: int, kills: int, output: Path | None) -> bool:
    outcomes = []
    for accident in (
        accidents.same_file_twice,
        accidents.two_people_one_payment,
        accidents.lost_answer,
    ):
        with scratch(server, accident.__name__) as url:
            outcomes.append(accident(url, rounds))
    outcomes.append(_kills(server, kills))
    speed = [_speed(server, 4000, workers) for workers in (1, 2, 4)]

    with psycopg.connect(server) as conn:
        postgres = conn.info.parameter_status("server_version")
    for outcome in outcomes:
        print(f"\n{outcome.question}")
        print(f"  usual way: {outcome.usual_wrong} of {outcome.rounds} wrong")
        print(f"  ledger:    {outcome.ledger_wrong} of {outcome.rounds} wrong")
        if outcome.notes:
            print("  " + ", ".join(f"{name} {count}" for name, count in outcome.notes.items()))
    print()
    for row in speed:
        print(
            f"{row['workers']} workers: {row['matched_per_second']} payments matched per second, "
            f"{row['imported_per_second']} lines imported per second"
        )
    if output:
        result = {
            "measured_on": date.today().isoformat(),
            "system": f"{platform.system()} {platform.release()}, {os.cpu_count()} threads",
            "python": platform.python_version(),
            "postgres": postgres,
            "accidents": [asdict(outcome) for outcome in outcomes],
            "speed": speed,
        }
        output.write_text(json.dumps(result, indent=2) + "\n", "utf-8", newline="\n")
    return not any(outcome.ledger_wrong for outcome in outcomes)
