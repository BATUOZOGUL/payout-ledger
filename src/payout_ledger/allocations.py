"""Explain money: connect a movement to the invoices or the card payout it belongs to."""

from dataclasses import dataclass
from typing import Literal

import psycopg

from . import journal, outbox
from .db import Connection
from .problems import Conflict, NotFound, Problem


@dataclass(frozen=True)
class Target:
    kind: Literal["invoice", "settlement"]
    id: int
    cents: int


HOLDING = {"bank": journal.UNIDENTIFIED, "card_sale": journal.UNASSIGNED_SALES}
SETTLES = {"invoice": journal.RECEIVABLE, "settlement": journal.PROVIDER}


def allocate(conn: Connection, movement_id: int, targets: list[Target], actor: str) -> list[int]:
    """Allocate (part of) a movement. All targets succeed or none does.

    Locks are taken in one order everywhere: movement, invoices by id, settlements by id.
    """
    if not targets or any(target.cents == 0 for target in targets):
        raise Problem("no_amount", "Give at least one target, each with an amount.")
    if len({(target.kind, target.id) for target in targets}) != len(targets):
        raise Problem("repeated_target", "Name every invoice or payout once.")
    movement = conn.execute(
        "select * from movement where id = %s for update", (movement_id,)
    ).fetchone()
    if not movement:
        raise NotFound("unknown_movement", f"There is no movement {movement_id}.")
    if movement["kind"] == "card_sale" and any(t.kind == "settlement" for t in targets):
        raise Problem("wrong_target", "A card sale belongs to an invoice, not to a payout.")

    created = []
    for target in sorted(targets, key=lambda t: (t.kind, t.id)):
        entry = journal.post(
            conn,
            _next_source(conn),
            movement["booked_on"],
            actor,
            [(HOLDING[movement["kind"]], target.cents), (SETTLES[target.kind], -target.cents)],
        )
        created.append(_insert(conn, movement_id, target, entry))
        if target.kind == "invoice":
            _announce(conn, target.id, target.cents)
    conn.execute(
        """update movement
           set examined_at = now(),
               review_reason = case when allocated_cents = cents then null
                                    else coalesce(review_reason, 'remainder') end
           where id = %s""",
        (movement_id,),
    )
    return created


def reverse(conn: Connection, allocation_id: int, actor: str) -> int:
    """Undo an allocation by booking its opposite. The movement goes back to review."""
    row = conn.execute("select * from allocation where id = %s", (allocation_id,)).fetchone()
    if not row:
        raise NotFound("unknown_allocation", f"There is no allocation {allocation_id}.")
    if row["reverses"]:
        raise Problem("is_reversal", "A reversal cannot be reversed. Allocate the money again.")
    conn.execute("select from movement where id = %s for update", (row["movement_id"],))
    if conn.execute("select id from allocation where reverses = %s", (allocation_id,)).fetchone():
        raise Conflict("already_reversed", f"Allocation {allocation_id} was reversed before.")
    entry = journal.reverse(conn, row["entry_id"], actor)
    kind: Literal["invoice", "settlement"] = "invoice" if row["invoice_id"] else "settlement"
    target = Target(kind, row["invoice_id"] or row["settlement_id"], -row["cents"])
    reversal = _insert(conn, row["movement_id"], target, entry, reverses=allocation_id)
    if kind == "invoice":
        _announce(conn, target.id, target.cents)
    conn.execute(
        "update movement set review_reason = 'reversed' where id = %s", (row["movement_id"],)
    )
    return reversal


def _next_source(conn: Connection) -> str:
    row = conn.execute("select gen_random_uuid() as id").fetchone()
    assert row
    return f"allocation:{row['id']}"


def _insert(
    conn: Connection, movement_id: int, target: Target, entry: int, reverses: int | None = None
) -> int:
    try:
        with conn.transaction():
            row = conn.execute(
                """insert into allocation
                       (movement_id, invoice_id, settlement_id, cents, entry_id, reverses)
                   values (%s, %s, %s, %s, %s, %s) returning id""",
                (
                    movement_id,
                    target.id if target.kind == "invoice" else None,
                    target.id if target.kind == "settlement" else None,
                    target.cents,
                    entry,
                    reverses,
                ),
            ).fetchone()
    except psycopg.errors.ForeignKeyViolation as error:
        raise NotFound("unknown_target", f"There is no {target.kind} {target.id}.") from error
    except psycopg.errors.CheckViolation as error:
        raise Conflict(
            "does_not_fit",
            {
                "movement": "The amount is more than what is left of this movement.",
                "invoice": "The amount is more than what is open on this invoice.",
                "settlement": "The amount is more than what is open on this payout.",
            }.get(error.diag.table_name or "", "This money or payout has been replaced."),
        ) from error
    assert row
    return int(row["id"])


def _announce(conn: Connection, invoice_id: int, change: int) -> None:
    """Tell other systems when an invoice becomes fully paid, or stops being so."""
    invoice = conn.execute(
        "select number, cents, paid_cents from invoice where id = %s", (invoice_id,)
    ).fetchone()
    assert invoice
    before = invoice["paid_cents"] - change
    if invoice["paid_cents"] == invoice["cents"]:
        outbox.emit(conn, "invoice.paid", {"invoice": invoice["number"]})
    elif before == invoice["cents"]:
        outbox.emit(conn, "invoice.reopened", {"invoice": invoice["number"]})
