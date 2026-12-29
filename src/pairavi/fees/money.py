"""Rupee amounts: Indian digit grouping (1,25,000) and the JSON number type used by the API."""

from decimal import ROUND_HALF_UP, Decimal
from typing import Annotated

from pydantic import Field, PlainSerializer

_TWO = Decimal("0.01")

# Amounts are exact decimals inside Pairavi and plain JSON numbers on the wire.
Money = Annotated[
    Decimal,
    Field(max_digits=14, decimal_places=2),
    PlainSerializer(lambda v: float(v), return_type=float, when_used="json"),
]
PositiveMoney = Annotated[
    Decimal,
    Field(gt=0, le=Decimal("1000000000"), max_digits=14, decimal_places=2),
    PlainSerializer(lambda v: float(v), return_type=float, when_used="json"),
]


def format_inr(amount: Decimal | int | float | str, *, symbol: bool = True) -> str:
    """'₹ 1,25,000'; paise are shown only when there are some ('₹ 12,34,567.50')."""
    value = Decimal(str(amount)).quantize(_TWO, rounding=ROUND_HALF_UP)
    negative = value < 0
    whole, _, frac = f"{abs(value):.2f}".partition(".")
    if len(whole) > 3:
        head, tail = whole[:-3], whole[-3:]
        groups: list[str] = []
        while len(head) > 2:
            groups.insert(0, head[-2:])
            head = head[:-2]
        if head:
            groups.insert(0, head)
        whole = ",".join([*groups, tail])
    text = whole if frac == "00" else f"{whole}.{frac}"
    if negative:
        text = "-" + text
    return f"₹ {text}" if symbol else text
