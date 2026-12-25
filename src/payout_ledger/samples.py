"""Files in the formats of a bank and a card provider, filled with invented data."""

from collections.abc import Sequence
from datetime import date
from xml.sax.saxutils import escape

from .money import euros

# Check digits 00 are never valid, so this can not be anyone's account.
IBAN = "NL00TEST0000000001"
DAY = date(2026, 3, 2)

type BankLine = tuple[str, int, str, str]
"""Bank reference, cents, counterparty and payment reference."""


def camt(
    statement_id: str, opening: int, lines: Sequence[BankLine], day: date = DAY, iban: str = IBAN
) -> bytes:
    closing = opening + sum(cents for _, cents, _, _ in lines)
    entries = "".join(_entry(line, day) for line in lines)
    return f"""<?xml version="1.0" encoding="UTF-8"?>
<Document xmlns="urn:iso:std:iso:20022:tech:xsd:camt.053.001.08">
<BkToCstmrStmt><Stmt>
<Id>{escape(statement_id)}</Id>
<Acct><Id><IBAN>{iban}</IBAN></Id></Acct>
{_balance("OPBD", opening, day)}{_balance("CLBD", closing, day)}{entries}</Stmt></BkToCstmrStmt>
</Document>
""".encode()


def _amount(cents: int) -> str:
    direction = "CRDT" if cents >= 0 else "DBIT"
    return f'<Amt Ccy="EUR">{euros(abs(cents))}</Amt><CdtDbtInd>{direction}</CdtDbtInd>'


def _balance(code: str, cents: int, day: date) -> str:
    return (
        f"<Bal><Tp><CdOrPrtry><Cd>{code}</Cd></CdOrPrtry></Tp>{_amount(cents)}"
        f"<Dt><Dt>{day}</Dt></Dt></Bal>\n"
    )


def _entry(line: BankLine, day: date) -> str:
    reference, cents, name, text = line
    party = "Dbtr" if cents >= 0 else "Cdtr"
    return (
        f"<Ntry>{_amount(cents)}<Sts><Cd>BOOK</Cd></Sts><BookgDt><Dt>{day}</Dt></BookgDt>"
        f"<AcctSvcrRef>{escape(reference)}</AcctSvcrRef><NtryDtls><TxDtls>"
        f"<RltdPties><{party}><Pty><Nm>{escape(name)}</Nm></Pty></{party}></RltdPties>"
        f"<RmtInf><Ustrd>{escape(text)}</Ustrd></RmtInf></TxDtls></NtryDtls></Ntry>\n"
    )


type ReportLine = tuple[str, str, str, int]
"""Type, id, invoice number and cents."""


def report(batch: str, lines: Sequence[ReportLine], day: date = DAY) -> bytes:
    payout = sum(cents if kind == "sale" else -cents for kind, _, _, cents in lines)
    rows = [f"{kind},{id},{invoice},{day},{euros(cents)}" for kind, id, invoice, cents in lines]
    return "\n".join(
        ["type,id,invoice,date,amount", *rows, f"payout,{batch},,{day},{euros(payout)}", ""]
    ).encode()
