"""An invented week at an invented bicycle shop, with one example of everything that goes wrong."""

from datetime import date

from . import invoices, matching, samples, settlements, statements
from .db import Connection
from .problems import Problem

ACTOR = "demo"

INVOICES = [
    ("F2026-0101", "Studio Noord", 124900, date(2026, 3, 2)),
    ("F2026-0102", "J. Vermeer", 8950, date(2026, 3, 2)),
    ("F2026-0103", "Bakkerij De Halm", 45000, date(2026, 3, 2)),
    ("F2026-0104", "Bakkerij De Halm", 12500, date(2026, 3, 3)),
    ("F2026-0105", "S. Aydin", 23900, date(2026, 3, 3)),
    ("F2026-0106", "Lotte Prins", 6500, date(2026, 3, 3)),
    ("F2026-0107", "Tim de Wit", 6500, date(2026, 3, 4)),
    ("F2026-0108", "Atelier Maas", 310000, date(2026, 3, 4)),
    ("F2026-0109", "Kade 12", 78000, date(2026, 3, 5)),
    ("F2026-0110", "Noor Bakker", 12000, date(2026, 3, 5)),
    ("F2026-0111", "R. Janssen", 8000, date(2026, 3, 5)),
    ("F2026-0112", "Eva Smit", 21500, date(2026, 3, 5)),
]

FIRST_PAYOUT: list[samples.ReportLine] = [
    ("sale", "ch_1001", "F2026-0110", 12000),
    ("sale", "ch_1002", "F2026-0111", 8000),
    ("refund", "re_1003", "F2026-0110", 2000),
    ("fee", "fee_1004", "", 300),
]
SECOND_PAYOUT: list[samples.ReportLine] = [
    ("sale", "ch_1101", "F2026-0112", 21500),
    ("sale", "ch_1102", "", 4500),
    ("fee", "fee_1103", "", 390),
]

MONDAY: list[samples.BankLine] = [
    ("NTRF-5001", 124900, "Studio Noord", "Invoice F2026-0101"),
    ("NTRF-5002", 8950, "J. Vermeer", "f2026 0102 thank you"),
    ("NTRF-5003", 57500, "Bakkerij De Halm", "F2026-0103 and F2026-0104"),
    ("NTRF-5004", 17700, "Cardco Payments", "Payout PO-7K2M9QXA"),
]
FRIDAY: list[samples.BankLine] = [
    ("NTRF-5005", 100000, "Atelier Maas", "First part of F2026-0108"),
    ("NTRF-5006", 6500, "L Prins", "bell and basket"),
    ("NTRF-5007", 23800, "S. Aydin", "bike repair"),
    ("NTRF-5008", 8950, "J. Vermeer", "F2026-0102"),
    ("NTRF-5009", 78500, "Kade 12", "F2026-0109"),
    ("NTRF-5010", 25609, "Cardco Payments", "Payout PO-3H8T5RWB"),
    ("NTRF-5011", -4200, "Van Dijk Verhuur", "Rent storage box March"),
]


def seed(conn: Connection) -> None:
    if conn.execute("select id from journal_entry limit 1").fetchone():
        raise Problem("not_empty", "The demonstration needs an empty database.")
    with conn.transaction():
        for number, customer, cents, day in INVOICES:
            invoices.create(conn, number, customer, cents, day, ACTOR)
        monday, friday = date(2026, 3, 9), date(2026, 3, 13)
        for batch, lines, day in [
            ("PO-7K2M9QXA", FIRST_PAYOUT, monday),
            ("PO-3H8T5RWB", SECOND_PAYOUT, friday),
        ]:
            settlements.import_report(conn, "Cardco", samples.report(batch, lines, day), ACTOR)
        opening = 1_250_000
        closing = opening + sum(cents for _, cents, _, _ in MONDAY)
        statements.import_statement(conn, samples.camt("2026-11", opening, MONDAY, monday), ACTOR)
        statements.import_statement(conn, samples.camt("2026-12", closing, FRIDAY, friday), ACTOR)
    matching.run(conn)
