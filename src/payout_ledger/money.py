"""Money is whole cents everywhere. Text becomes cents here and nowhere else."""

import re

_AMOUNT = re.compile(r"(-?)(\d{1,12})\.(\d{2})")


def parse_cents(text: str) -> int:
    """Read an amount with a point and two decimals, the notation of CAMT and the card reports."""
    match = _AMOUNT.fullmatch(text.strip())
    if not match:
        raise ValueError(f"not an amount with two decimals: {text!r}")
    sign, whole, fraction = match.groups()
    cents = int(whole) * 100 + int(fraction)
    return -cents if sign else cents


def euros(cents: int) -> str:
    sign = "-" if cents < 0 else ""
    return f"{sign}{abs(cents) // 100}.{abs(cents) % 100:02d}"
