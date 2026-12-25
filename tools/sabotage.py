"""Break the program on purpose, one place at a time, and see whether the tests notice.

    python tools/sabotage.py [part of a name]

A passing test suite only means something if it can also fail.
"""

import os
import shutil
import subprocess
import sys
import tempfile
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

ROOT = Path(__file__).parent.parent
SQL = "migrations/002_open_items.sql"

# What is broken, in which file, the text that goes and what comes instead.
SABOTAGE = [
    (
        "an invoice can be overpaid",
        SQL,
        "paid_cents bigint not null default 0 check (paid_cents between 0 and cents)",
        "paid_cents bigint not null default 0",
    ),
    (
        "a payment can be spent twice",
        SQL,
        "check (allocated_cents between least(0, cents) and greatest(0, cents))",
        "",
    ),
    (
        "entries may be out of balance",
        "migrations/001_ledger.sql",
        "if total <> 0 or lines < 2",
        "if lines < 2",
    ),
    (
        "closed entries accept new lines",
        "migrations/001_ledger.sql",
        "and transaction_id = pg_current_xact_id()",
        "",
    ),
    (
        "a reversal forgets the journal",
        "allocations.py",
        'entry = journal.reverse(conn, row["entry_id"], actor)',
        'entry = row["entry_id"]',
    ),
    (
        "a correction leaves the old report booked",
        "settlements.py",
        'journal.reverse(conn, old["entry_id"], actor)',
        "pass",
    ),
    (
        "a correction forgets to look at the bank money again",
        "settlements.py",
        "set examined_at = null, review_reason = null",
        "set review_reason = null",
    ),
    (
        "a correction ignores money that arrives meanwhile",
        "settlements.py",
        "raise Overtaken",
        "pass",
    ),
    (
        "a late first version undoes the correction",
        "settlements.py",
        "for version in versions:",
        "for version in versions[-1:]:",
    ),
    (
        "the answer of a request is not kept",
        "requests.py",
        "if claimed.rowcount == 0:",
        "if False:",
    ),
    (
        "one cent of difference is accepted",
        "matching.py",
        "if items[0].open_cents != cents:",
        "if abs(items[0].open_cents - cents) > 1:",
    ),
    (
        "events are sent before they are certain",
        "lab/crash.py",
        "with conn.transaction():\n",
        "receive(other, f\"F2026-{row['id']:04d}\")\n                with conn.transaction():\n",
    ),
    (
        "invoices are locked in the order of the request",
        "allocations.py",
        "for target in sorted(targets, key=lambda t: (t.kind, t.id)):",
        "for target in targets:",
    ),
    (
        "a missing statement goes unnoticed",
        "statements.py",
        'if last and last["closing_cents"] != statement.opening_cents:',
        "if False:",
    ),
]


def survives(case: tuple[str, str, str, str]) -> tuple[str, bool]:
    """True when the tests still pass with the sabotage in place, which is bad."""
    name, file, old, new = case
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as folder:
        copy = Path(folder)
        shutil.copytree(ROOT / "src", copy / "src")
        shutil.copytree(ROOT / "tests", copy / "tests")
        shutil.copy(ROOT / "pyproject.toml", copy)
        target = copy / "src" / "payout_ledger" / file
        text = target.read_text("utf-8")
        if text.count(old) != 1:
            raise SystemExit(f"{name}: the text to replace is in {file} {text.count(old)} times")
        target.write_text(text.replace(old, new), "utf-8")
        result = subprocess.run(
            [sys.executable, "-m", "pytest", "-q", "-x", "-n", "3", "-p", "no:cacheprovider"],
            cwd=copy,
            env=os.environ | {"PYTHONPATH": str(copy / "src")},
            capture_output=True,
        )
        if result.returncode not in (0, 1, 2):
            raise SystemExit(f"{name}: the tests did not run\n{result.stdout.decode()[-2000:]}")
        return name, result.returncode == 0


def main() -> None:
    chosen = [case for case in SABOTAGE if len(sys.argv) < 2 or sys.argv[1] in case[0]]
    with ThreadPoolExecutor(4) as pool:
        results = list(pool.map(survives, chosen))
    for name, unnoticed in results:
        print(f"{'NOT NOTICED' if unnoticed else 'noticed    '}  {name}")
    missed = sum(unnoticed for _, unnoticed in results)
    print(f"{len(results) - missed} of {len(results)} noticed")
    sys.exit(bool(missed))


if __name__ == "__main__":
    main()
