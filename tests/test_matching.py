"""The decision on its own, without a database."""

import pytest
from hypothesis import given
from hypothesis import strategies as st

from payout_ledger.matching import Candidate, Match, Review, decide, references
from payout_ledger.money import euros, parse_cents


@pytest.mark.parametrize(
    ("text", "invoices", "payouts"),
    [
        ("F2026-0142", ["F2026-0142"], []),
        ("factuur f2026 0142 bedankt", ["F2026-0142"], []),
        ("F20260142", ["F2026-0142"], []),
        ("F20 26-01 42", ["F2026-0142"], []),
        ("F2026-0142/F2026-0143", ["F2026-0142", "F2026-0143"], []),
        ("F2026-0142 F2026-0142", ["F2026-0142"], []),
        ("payout po-ab12cd34.", [], ["PO-AB12CD34"]),
        # A longer number is a different number, and part of a word is no number at all.
        ("F2026-01425", [], []),
        ("REF2026-0142", [], []),
        ("DEPO-AB12CD34", [], []),
        ("", [], []),
    ],
)
def test_references(text: str, invoices: list[str], payouts: list[str]) -> None:
    assert references(text) == (invoices, payouts)


ADA = Candidate("invoice", 1, "F2026-0001", 1000)
BO = Candidate("invoice", 2, "F2026-0002", 500)
PAID = Candidate("invoice", 3, "F2026-0003", 0)
PAYOUT = Candidate("settlement", 9, "PO-AAAA0001", 700)


@pytest.mark.parametrize(
    ("cents", "text", "expected"),
    [
        (1000, "F2026-0001", [(1, 1000)]),
        (400, "F2026-0001", [(1, 400)]),
        (1500, "F2026-0001 F2026-0002", [(1, 1000), (2, 500)]),
        (700, "PO-AAAA0001", [(9, 700)]),
        (1001, "F2026-0001", "amount_differs"),
        (1499, "F2026-0001 F2026-0002", "amount_differs"),
        (1000, "F2026-0003", "already_paid"),
        (1000, "F2026-0001 F2026-7777", "unknown_reference"),
        (1700, "F2026-0001 PO-AAAA0001", "mixed_references"),
        (699, "PO-AAAA0001", "amount_differs"),
        (-1000, "F2026-0001", "money_out"),
        (1000, "", "no_reference"),
    ],
)
def test_decide(cents: int, text: str, expected: list[tuple[int, int]] | str) -> None:
    decision = decide(cents, text, [ADA, BO, PAID, PAYOUT])
    if isinstance(expected, str):
        assert decision == Review(expected)
    else:
        assert isinstance(decision, Match)
        assert [(t.id, t.cents) for t in decision.targets] == expected


@given(st.integers(-5000, 5000).filter(bool), st.text(max_size=60))
def test_a_match_always_uses_the_exact_amount(cents: int, noise: str) -> None:
    decision = decide(cents, f"{noise} F2026-0001 F2026-0002", [ADA, BO])
    if isinstance(decision, Match):
        assert sum(target.cents for target in decision.targets) == cents
        assert all(target.cents > 0 for target in decision.targets)


@given(st.integers(-(10**13), 10**13))
def test_money_survives_the_round_trip(cents: int) -> None:
    assert parse_cents(euros(cents)) == cents


@pytest.mark.parametrize("text", ["1", "1.5", "1,50", "1.234,56", "1e3", "", "1.505", "+1.00"])
def test_unclear_amounts_are_refused(text: str) -> None:
    with pytest.raises(ValueError, match="two decimals"):
        parse_cents(text)
