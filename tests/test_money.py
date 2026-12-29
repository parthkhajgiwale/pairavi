"""Rupee formatting (Indian digit grouping). No database needed."""

from decimal import Decimal

import pytest

from pairavi.fees.money import format_inr


@pytest.mark.parametrize(
    ("value", "shown"),
    [
        (0, "₹ 0"),
        (5, "₹ 5"),
        (999, "₹ 999"),
        (1000, "₹ 1,000"),
        (12345, "₹ 12,345"),
        (100000, "₹ 1,00,000"),
        (125000, "₹ 1,25,000"),
        (1250000, "₹ 12,50,000"),
        (10000000, "₹ 1,00,00,000"),
        (123456789, "₹ 12,34,56,789"),
        (Decimal("1234567.50"), "₹ 12,34,567.50"),
        (Decimal("0.5"), "₹ 0.50"),
        (Decimal("5000.00"), "₹ 5,000"),
        ("2500", "₹ 2,500"),
        (12.5, "₹ 12.50"),
        (-125000, "₹ -1,25,000"),
        (Decimal("999.995"), "₹ 1,000"),  # rounds to paise, half up
    ],
)
def test_format_inr(value: object, shown: str) -> None:
    assert format_inr(value) == shown  # type: ignore[arg-type]


def test_without_symbol() -> None:
    assert format_inr(125000, symbol=False) == "1,25,000"
