"""The accidents of the failure lab, in a short version that has to end without damage."""

from collections.abc import Callable

import pytest

from payout_ledger.lab import accidents


@pytest.mark.parametrize(
    ("accident", "rounds"),
    [
        (accidents.same_file_twice, 60),
        (accidents.two_people_one_payment, 60),
        (accidents.lost_answer, 20),
        (accidents.killed, 4),
    ],
)
def test_the_ledger_survives(
    url: str, accident: Callable[[str, int], accidents.Outcome], rounds: int
) -> None:
    outcome = accident(url, rounds)
    print(outcome)
    assert outcome.ledger_wrong == 0
