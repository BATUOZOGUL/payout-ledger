from payout_ledger import audit, demo
from payout_ledger.db import Connection


def test_the_demonstration_shows_every_kind_of_question(conn: Connection) -> None:
    demo.seed(conn)
    assert audit.differences(conn) == []
    rows = conn.execute("select review_reason as r from movement where review_reason is not null")
    assert sorted(row["r"] for row in rows) == [
        "already_paid",
        "amount_differs",
        "amount_differs",
        "no_reference",
        "no_reference",
        "no_reference",
        "no_reference",
    ]
