"""Bank statements in CAMT.053, the XML format European banks deliver."""

import hashlib
from dataclasses import dataclass
from datetime import date
from xml.etree.ElementTree import Element, ParseError

from defusedxml.common import DefusedXmlException
from defusedxml.ElementTree import fromstring

from . import journal
from .db import Connection
from .money import euros, parse_cents
from .problems import Conflict, Problem


@dataclass(frozen=True)
class Entry:
    reference: str
    booked_on: date
    cents: int
    counterparty: str
    text: str


@dataclass(frozen=True)
class Statement:
    iban: str
    id: str
    opening_cents: int
    closing_cents: int
    opened_on: date
    entries: tuple[Entry, ...]


def parse(xml: bytes) -> Statement:
    try:
        root = fromstring(xml)
    except (ParseError, DefusedXmlException) as error:
        raise Problem("unreadable_statement", f"This is not a safe XML file: {error}") from error
    statements = root.findall(".//{*}Stmt")
    if len(statements) != 1:
        raise Problem("unreadable_statement", f"Expected one statement, found {len(statements)}.")
    node = statements[0]
    try:
        balances = {
            _text(balance, "Tp/CdOrPrtry/Cd"): (_signed(balance), _day(balance, "Dt/Dt"))
            for balance in node.findall("{*}Bal")
        }
        entries = tuple(_entry(entry) for entry in node.findall("{*}Ntry"))
        opening, opened_on = balances["OPBD"]
        statement = Statement(
            iban=_text(node, "Acct/Id/IBAN"),
            id=_text(node, "Id"),
            opening_cents=opening,
            closing_cents=balances["CLBD"][0],
            opened_on=opened_on,
            entries=entries,
        )
    except KeyError as error:
        raise Problem("unreadable_statement", f"The statement has no balance {error}.") from error
    except ValueError as error:
        raise Problem("unreadable_statement", str(error)) from error

    total = sum(entry.cents for entry in entries)
    if opening + total != statement.closing_cents:
        raise Problem(
            "totals_differ",
            f"Opening balance {euros(opening)} plus the lines {euros(total)} is not the closing "
            f"balance {euros(statement.closing_cents)}. The file is incomplete or damaged.",
        )
    if len({entry.reference for entry in entries}) != len(entries):
        raise Problem("repeated_line", "Two lines on this statement have the same bank reference.")
    return statement


def import_statement(conn: Connection, xml: bytes, actor: str) -> tuple[int, bool]:
    """Book every line of a statement. Returns its id, and whether it was new."""
    statement = parse(xml)
    digest = hashlib.sha256(xml).hexdigest()
    # One import per account at a time: each statement has to continue the one before it.
    conn.execute("select pg_advisory_xact_lock(hashtextextended(%s, 0))", (statement.iban,))
    known = conn.execute(
        "select id, sha256 from bank_statement where iban = %s and statement_id = %s",
        (statement.iban, statement.id),
    ).fetchone()
    if known:
        if known["sha256"] != digest:
            raise Conflict(
                "statement_changed",
                f"Statement {statement.id} was imported before with different contents.",
            )
        return known["id"], False

    last = conn.execute(
        "select closing_cents from bank_statement where iban = %s order by id desc limit 1",
        (statement.iban,),
    ).fetchone()
    if last and last["closing_cents"] != statement.opening_cents:
        raise Conflict(
            "statement_missing",
            f"The last statement closed at {euros(last['closing_cents'])} and this one opens at "
            f"{euros(statement.opening_cents)}. Import the statement in between first.",
        )
    if not last and statement.opening_cents:
        journal.post(
            conn,
            f"opening:{statement.iban}",
            statement.opened_on,
            actor,
            [
                (journal.BANK, statement.opening_cents),
                (journal.OPENING, -statement.opening_cents),
            ],
        )

    row = conn.execute(
        """insert into bank_statement (iban, statement_id, sha256, opening_cents, closing_cents)
           values (%s, %s, %s, %s, %s) returning id""",
        (
            statement.iban,
            statement.id,
            digest,
            statement.opening_cents,
            statement.closing_cents,
        ),
    ).fetchone()
    assert row
    for entry in statement.entries:
        source = f"bank:{statement.iban}:{entry.reference}"
        inserted = conn.execute(
            """insert into movement
                   (kind, source, booked_on, cents, counterparty, reference, statement_id)
               values ('bank', %s, %s, %s, %s, %s, %s) on conflict do nothing returning id""",
            (source, entry.booked_on, entry.cents, entry.counterparty, entry.text, row["id"]),
        ).fetchone()
        if not inserted:
            raise Conflict(
                "line_seen_before", f"Bank line {entry.reference} is also on another statement."
            )
        journal.post(
            conn,
            source,
            entry.booked_on,
            actor,
            [(journal.BANK, entry.cents), (journal.UNIDENTIFIED, -entry.cents)],
        )
    return row["id"], True


def _path(path: str) -> str:
    return "/".join(f"{{*}}{part}" for part in path.split("/"))


def _text(node: Element, path: str) -> str:
    text = node.findtext(_path(path))
    if not text or not text.strip():
        raise ValueError(f"{path} is missing.")
    return text.strip()


def _day(node: Element, path: str) -> date:
    return date.fromisoformat(_text(node, path)[:10])


def _signed(node: Element) -> int:
    amount = node.find("{*}Amt")
    if amount is None or amount.get("Ccy") != "EUR":
        raise ValueError("Every amount has to be in euros.")
    cents = parse_cents(amount.text or "")
    if cents < 0:
        raise ValueError("CAMT amounts have no sign. CdtDbtInd gives the direction.")
    direction = _text(node, "CdtDbtInd")
    if direction not in ("CRDT", "DBIT"):
        raise ValueError(f"Unknown direction {direction}.")
    return cents if direction == "CRDT" else -cents


def _entry(node: Element) -> Entry:
    cents = _signed(node)
    if cents == 0:
        raise ValueError("A statement line has no amount.")
    party = "Dbtr" if cents > 0 else "Cdtr"
    name = next(
        (
            found.strip()
            for path in (f"RltdPties/{party}/Pty/Nm", f"RltdPties/{party}/Nm")
            if (found := node.findtext(f"{{*}}NtryDtls/{{*}}TxDtls/{_path(path)}"))
        ),
        "",
    )
    remittance = node.findall(_path("NtryDtls/TxDtls/RmtInf/Ustrd"))
    return Entry(
        reference=_text(node, "AcctSvcrRef"),
        booked_on=_day(node, "BookgDt/Dt"),
        cents=cents,
        counterparty=name,
        text=" ".join((part.text or "").strip() for part in remittance),
    )
