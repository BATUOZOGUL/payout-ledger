"""Decide which invoice or payout a movement belongs to.

`decide` is a pure function with one principle: only an explicit reference is evidence. An equal
amount or a familiar name is a hint for a person, never a reason to book.
"""

import re
from collections.abc import Iterable
from dataclasses import dataclass

from . import allocations
from .allocations import Target
from .db import Connection, Row, in_transaction
from .problems import Conflict

ACTOR = "matcher"

# People and banks add spaces and hyphens, and statement lines wrap in the middle of a number.
_INVOICE = re.compile(r"(?<![A-Z0-9])F[\s-]*((?:\d\s?){4})[\s-]*((?:\d\s?){3}\d)(?!\s?\d)")
_PAYOUT = re.compile(r"(?<![A-Z0-9])PO[\s-]*([A-Z0-9]{8})(?![A-Z0-9])")


@dataclass(frozen=True)
class Candidate:
    """Something that can still be paid: an invoice or a card payout."""

    kind: str
    id: int
    number: str
    open_cents: int
    party: str = ""


@dataclass(frozen=True)
class Match:
    targets: list[Target]


@dataclass(frozen=True)
class Review:
    reason: str


def references(text: str) -> tuple[list[str], list[str]]:
    """The invoice numbers and payout numbers in a payment reference, without repeats."""
    upper = text.upper()
    invoices = [
        f"F{re.sub(r'\s', '', year)}-{re.sub(r'\s', '', serial)}"
        for year, serial in _INVOICE.findall(upper)
    ]
    payouts = [f"PO-{batch}" for batch in _PAYOUT.findall(upper)]
    return list(dict.fromkeys(invoices)), list(dict.fromkeys(payouts))


def decide(cents: int, text: str, known: Iterable[Candidate]) -> Match | Review:
    invoice_numbers, payout_numbers = references(text)
    found = {candidate.number: candidate for candidate in known}
    if not invoice_numbers and not payout_numbers:
        return Review("no_reference")
    if invoice_numbers and payout_numbers:
        return Review("mixed_references")
    numbers = invoice_numbers or payout_numbers
    if any(number not in found for number in numbers):
        return Review("unknown_reference")
    items = [found[number] for number in numbers]

    if payout_numbers:
        if len(items) > 1:
            return Review("several_payouts")
        # A payout is one transfer. One cent of difference is a question for the provider.
        if items[0].open_cents == 0:
            return Review("already_paid")
        if items[0].open_cents != cents:
            return Review("amount_differs")
        return Match([Target("settlement", items[0].id, cents)])

    if cents < 0:
        return Review("money_out")
    if any(item.open_cents == 0 for item in items):
        return Review("already_paid")
    if len(items) == 1 and cents < items[0].open_cents:
        return Match([Target("invoice", items[0].id, cents)])
    if cents != sum(item.open_cents for item in items):
        return Review("amount_differs")
    return Match([Target("invoice", item.id, item.open_cents) for item in items])


def run(conn: Connection, batch: int = 100) -> dict[str, int]:
    """Examine everything that is waiting. Several workers can do this at the same time."""
    totals = {"matched": 0, "review": 0}
    while counts := in_transaction(conn, lambda: _batch(conn, batch)):
        for outcome, count in counts.items():
            totals[outcome] += count
    return totals


def _batch(conn: Connection, size: int) -> dict[str, int]:
    movements = conn.execute(
        """select id, cents, allocated_cents, reference from movement
           where examined_at is null and not void
           order by id limit %s for update skip locked""",
        (size,),
    ).fetchall()
    counts = {"matched": 0, "review": 0}
    for movement in movements:
        counts[_examine(conn, movement)] += 1
    return counts if movements else {}


def _examine(conn: Connection, movement: Row) -> str:
    known = _lock_named(conn, movement["reference"])
    decision = decide(movement["cents"] - movement["allocated_cents"], movement["reference"], known)
    if isinstance(decision, Match):
        try:
            with conn.transaction():
                allocations.allocate(conn, movement["id"], decision.targets, ACTOR)
            return "matched"
        except Conflict:
            decision = Review("amount_differs")
    conn.execute(
        "update movement set examined_at = now(), review_reason = %s where id = %s",
        (decision.reason, movement["id"]),
    )
    return "review"


def _lock_named(conn: Connection, text: str) -> list[Candidate]:
    """What the reference names, locked so the amounts are still true when they are booked."""
    invoices, payouts = references(text)
    rows: list[Row] = []
    if invoices:
        rows += conn.execute(
            """select 'invoice' as kind, id, number, cents - paid_cents as open_cents,
                      customer as party
               from invoice where number = any(%s) order by id for update""",
            (invoices,),
        ).fetchall()
    if payouts:
        rows += conn.execute(
            """select 'settlement' as kind, id, batch as number,
                      payout_cents - received_cents as open_cents, provider as party
               from settlement where batch = any(%s) and superseded_at is null
               order by id for update""",
            (payouts,),
        ).fetchall()
    return [Candidate(**row) for row in rows]


def suggestions(conn: Connection, movement: Row, limit: int = 8) -> list[Row]:
    """Hints for the person who reviews a movement, each with the facts it is based on."""
    invoices, payouts = references(movement["reference"])
    left = movement["cents"] - movement["allocated_cents"]
    return conn.execute(
        """select * from (
             select 'invoice' as kind, id, number, customer as party,
                    cents - paid_cents as open_cents, cents as total_cents,
                    number = any(%(invoices)s) as named,
                    cents - paid_cents = %(left)s as same_amount,
                    lower(customer) = lower(%(party)s) as same_party
             from invoice
             where %(left)s > 0
               and (number = any(%(invoices)s)
                    or (paid_cents < cents
                        and (cents - paid_cents = %(left)s or lower(customer) = lower(%(party)s))))
             union all
             select 'settlement', id, batch, provider, payout_cents - received_cents, payout_cents,
                    batch = any(%(payouts)s), payout_cents - received_cents = %(left)s, false
             from settlement
             where superseded_at is null and %(kind)s = 'bank'
               and (batch = any(%(payouts)s)
                    or (received_cents <> payout_cents
                        and payout_cents - received_cents = %(left)s))
           ) hint
           order by named desc, same_amount desc, same_party desc, number limit %(limit)s""",
        {
            "invoices": invoices,
            "payouts": payouts,
            "left": left,
            "party": movement["counterparty"],
            "kind": movement["kind"],
            "limit": limit,
        },
    ).fetchall()
