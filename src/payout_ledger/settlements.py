"""Payout reports of a card provider: which sales, refunds and fees make up one bank transfer."""

import csv
import hashlib
import io
from dataclasses import dataclass
from datetime import date
from typing import Literal, cast

from . import allocations, journal
from .db import Connection, Overtaken, Row
from .money import euros, parse_cents
from .problems import Problem

COLUMNS = ["type", "id", "invoice", "date", "amount"]


@dataclass(frozen=True)
class Line:
    type: Literal["sale", "refund", "fee"]
    id: str
    invoice: str
    day: date
    cents: int


@dataclass(frozen=True)
class Report:
    batch: str
    paid_out_on: date
    payout_cents: int
    lines: tuple[Line, ...]


def parse(data: bytes) -> Report:
    """Read a report. Its last row is the payout, which has to follow from the rows above it."""
    try:
        reader = csv.DictReader(io.StringIO(data.decode("utf-8-sig")), strict=True)
        if reader.fieldnames != COLUMNS:
            raise ValueError(f"The columns must be {', '.join(COLUMNS)}.")
        rows = list(reader)
        if not rows or rows[-1]["type"] != "payout":
            raise ValueError("The last row must be the payout.")
        lines = []
        for number, row in enumerate(rows[:-1], start=2):
            if row["type"] not in ("sale", "refund", "fee") or not row["id"]:
                raise ValueError(f"Row {number} needs a known type and an id.")
            cents = parse_cents(row["amount"])
            if cents <= 0:
                raise ValueError(f"Row {number} needs a positive amount: the type gives the sign.")
            kind = cast(Literal["sale", "refund", "fee"], row["type"])
            lines.append(
                Line(kind, row["id"], row["invoice"], date.fromisoformat(row["date"]), cents)
            )
        payout = rows[-1]
        report = Report(
            batch=payout["id"],
            paid_out_on=date.fromisoformat(payout["date"]),
            payout_cents=parse_cents(payout["amount"]),
            lines=tuple(lines),
        )
    except (ValueError, TypeError, AttributeError, csv.Error) as error:
        raise Problem("unreadable_report", str(error)) from error
    if len({line.id for line in lines}) != len(lines):
        raise Problem("repeated_line", "Two rows of this report have the same id.")
    expected = total(report, "sale") - total(report, "refund") - total(report, "fee")
    if expected != report.payout_cents:
        raise Problem(
            "totals_differ",
            f"Sales minus refunds and fees is {euros(expected)}, but the report says "
            f"{euros(report.payout_cents)} was paid out.",
        )
    return report


def total(report: Report, kind: str) -> int:
    return sum(line.cents for line in report.lines if line.type == kind)


def import_report(conn: Connection, provider: str, data: bytes, actor: str) -> tuple[int, bool]:
    """Book a report. The same file again changes nothing, a corrected file replaces the first."""
    report = parse(data)
    digest = hashlib.sha256(data).hexdigest()
    conn.execute(
        "select pg_advisory_xact_lock(hashtextextended(%s, 0))", (f"{provider}:{report.batch}",)
    )
    versions = conn.execute(
        "select * from settlement where provider = %s and batch = %s order by version",
        (provider, report.batch),
    ).fetchall()
    # An older version that arrives late is also a repeat. It must not undo the correction.
    for version in versions:
        if version["sha256"] == digest:
            return version["id"], False
    if versions:
        _withdraw(conn, versions[-1], actor)

    number = len(versions) + 1
    source = f"settlement:{provider}:{report.batch}:v{number}"
    entry = journal.post(
        conn,
        source,
        report.paid_out_on,
        actor,
        [
            (journal.PROVIDER, report.payout_cents),
            (journal.FEES, total(report, "fee")),
            (journal.REFUNDS, total(report, "refund")),
            (journal.UNASSIGNED_SALES, -total(report, "sale")),
        ],
    )
    row = conn.execute(
        """insert into settlement
               (provider, batch, version, sha256, paid_out_on, payout_cents, entry_id)
           values (%s, %s, %s, %s, %s, %s, %s) returning id""",
        (provider, report.batch, number, digest, report.paid_out_on, report.payout_cents, entry),
    ).fetchone()
    assert row
    for line in report.lines:
        if line.type != "sale":
            continue
        inserted = conn.execute(
            """insert into movement
                   (kind, source, booked_on, cents, counterparty, reference, settlement_id)
               values ('card_sale', %s, %s, %s, %s, %s, %s) on conflict do nothing returning id""",
            (f"sale:{provider}:{line.id}", line.day, line.cents, provider, line.invoice, row["id"]),
        ).fetchone()
        if not inserted:
            raise Problem("sale_seen_before", f"Sale {line.id} is also in another payout.")
    return row["id"], True


def _withdraw(conn: Connection, old: Row, actor: str) -> None:
    """Take an old version out of the books, and put the money it explained back in the queue."""
    movements = conn.execute(
        """select id from movement
           where settlement_id = %(id)s
              or id in (select movement_id from allocation where settlement_id = %(id)s)
           order by id for update""",
        old,
    ).fetchall()
    ids = [movement["id"] for movement in movements]
    open_allocations = conn.execute(
        """select a.id from allocation a join movement m on m.id = a.movement_id
           where a.movement_id = any(%s) and a.reverses is null
             and (a.settlement_id = %s or m.settlement_id = %s)
             and not exists (select from allocation r where r.reverses = a.id)
           order by a.invoice_id nulls last, a.id""",
        (ids, old["id"], old["id"]),
    ).fetchall()
    for allocation in open_allocations:
        allocations.reverse(conn, allocation["id"], actor)
    # From here on the trigger refuses new money for this version. Money that arrived after the
    # query above makes this statement match nothing, and then everything is done again.
    replaced = conn.execute(
        "update settlement set superseded_at = now() where id = %s and received_cents = 0",
        (old["id"],),
    )
    if replaced.rowcount == 0:
        raise Overtaken
    journal.reverse(conn, old["entry_id"], actor)
    conn.execute("update movement set void = true where settlement_id = %s", (old["id"],))
    conn.execute(
        """update movement set examined_at = null, review_reason = null
           where id = any(%s) and kind = 'bank'""",
        (ids,),
    )
