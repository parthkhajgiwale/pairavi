"""Understand 'file 14, 5000 fee received by UPI' (FR-FEE-04). Deterministic, no AI.

Ported from the Pairavi 1.2 prototype, with fixes: the file reference is read strictly (the
prototype could read 'file 14 5000' as file 145000), several amounts or several modes are
reported instead of guessed, and a date written out in the sentence is not mistaken for money.

This only *understands* the sentence. It never saves anything: the person sees the proposal
and confirms it, and only then is a payment recorded.
Speech recognition normally writes numbers as digits; spoken Hindi amounts are supported for
the common forms ('पाँच हज़ार', 'दो लाख', 'पचास हजार'). The full spoken-number
normaliser arrives with dictation (Module 5).
"""

import re
from dataclasses import dataclass, field
from datetime import date, timedelta
from decimal import Decimal
from typing import Literal

Intent = Literal["add", "query", "none"]

HI_NUM = {
    "एक": 1, "दो": 2, "तीन": 3, "चार": 4, "पाँच": 5, "पांच": 5, "छह": 6, "छः": 6, "छे": 6,
    "सात": 7, "आठ": 8, "नौ": 9, "दस": 10, "ग्यारह": 11, "बारह": 12, "पंद्रह": 15, "बीस": 20,
    "पच्चीस": 25, "तीस": 30, "चालीस": 40, "पैंतालीस": 45, "पचास": 50, "साठ": 60,
    "पचहत्तर": 75, "अस्सी": 80, "नब्बे": 90,
}  # fmt: skip
UNITS = {
    "हजार": 1_000, "हज़ार": 1_000, "thousand": 1_000, "k": 1_000,
    "लाख": 100_000, "lakh": 100_000, "lac": 100_000,
    "करोड़": 10_000_000, "करोड": 10_000_000, "crore": 10_000_000,
    "सौ": 100, "hundred": 100,
}  # fmt: skip
_UNIT_ALT = "|".join(sorted(map(re.escape, UNITS), key=len, reverse=True))
_WORD_ALT = "|".join(sorted(map(re.escape, HI_NUM), key=len, reverse=True))

MODES: list[tuple[str, str]] = [
    (r"upi|यूपीआई|यू\s*पी\s*आई|phonepe|gpay|google\s*pay|paytm", "upi"),
    (r"नकद|कैश|cash", "cash"),
    (r"चेक|cheque|check", "cheque"),
    (r"बैंक|bank|ट्रांसफर|transfer|neft|rtgs|imps", "bank_transfer"),
]
_FILE_KEYWORD = r"(?:फ़ाइल|फाइल|file)"
_FILE_REF = re.compile(
    rf"{_FILE_KEYWORD}\s*(?:(?:नंबर|नम्बर|क्रमांक|number|no\.?)\s*)?"
    r"(?:(?P<code>[A-Za-z][A-Za-z0-9]{1,9})\s*[/\-]\s*)?"
    r"(?:(?P<year>\d{4})\s*[/\-]\s*)?"
    r"(?P<num>\d{1,5})",
    re.I,
)
_DATE = re.compile(r"\b(\d{1,2})[-/.](\d{1,2})[-/.](\d{4})\b")
_DIGITS_AMOUNT = re.compile(
    rf"(?<![\d/.\-])(\d[\d,]*(?:\.\d{{1,2}})?)\s*(?P<unit>{_UNIT_ALT})?(?![\d/.\-]\d)", re.I
)
_WORD_AMOUNT = re.compile(rf"(?P<word>{_WORD_ALT})\s*(?P<unit>{_UNIT_ALT})")
_RECEIVED = re.compile(
    r"मिली|मिले|मिला|प्राप्त|जमा|दिए|दिये|दी\b|received|paid|deposited|receipt", re.I
)
_FEE = re.compile(r"फीस|फ़ीस|शुल्क|fees?\b", re.I)


@dataclass
class FeeCommand:
    intent: Intent = "none"
    file_query: str | None = None  # e.g. "14", "2026/0014", "ABC/2026/0014"
    amount: Decimal | None = None
    mode: str | None = None
    paid_on: date | None = None
    assumptions: list[str] = field(default_factory=list)
    problems: list[str] = field(default_factory=list)


def _amounts(rest: str) -> list[Decimal]:
    found: list[tuple[int, Decimal]] = []
    taken: list[tuple[int, int]] = []
    for m in _WORD_AMOUNT.finditer(rest):
        found.append((m.start(), Decimal(HI_NUM[m.group("word")] * UNITS[m.group("unit")])))
        taken.append(m.span())
    for m in _DIGITS_AMOUNT.finditer(rest):
        if any(a <= m.start() < b for a, b in taken):
            continue
        number = Decimal(m.group(1).replace(",", ""))
        unit = (m.group("unit") or "").lower()
        found.append((m.start(), number * UNITS.get(unit, 1)))
    return [v for _, v in sorted(found)]


def parse_fee_command(text: str, today: date) -> FeeCommand:
    t = (text or "").strip()[:500]
    cmd = FeeCommand()
    ref = _FILE_REF.search(t)
    if not ref or not _FEE.search(t):
        return cmd
    parts = [ref.group("code"), ref.group("year"), ref.group("num")]
    cmd.file_query = "/".join(p for p in parts if p)

    if not _RECEIVED.search(t):
        cmd.intent = "query"
        return cmd
    cmd.intent = "add"
    rest = t[ref.end() :]

    # A date written in the sentence (12/12/2026) is a date, not an amount.
    d = _DATE.search(rest)
    if d:
        try:
            cmd.paid_on = date(int(d.group(3)), int(d.group(2)), int(d.group(1)))
        except ValueError:
            cmd.problems.append("the date in the sentence is not a real date")
        rest = rest[: d.start()] + " " + rest[d.end() :]
    elif re.search(r"\bकल\b|yesterday", rest, re.I):
        cmd.paid_on = today - timedelta(days=1)
        cmd.assumptions.append("'कल' taken as yesterday, because the fee has already been received")
    else:
        cmd.paid_on = today
        if not re.search(r"आज|today", rest, re.I):
            cmd.assumptions.append("no date said, so today")

    amounts = _amounts(rest)
    if not amounts:
        cmd.problems.append("no amount found")
    elif len(amounts) > 1:
        cmd.problems.append("more than one amount in the sentence; say it again with one amount")
    elif amounts[0] <= 0:
        cmd.problems.append("the amount must be more than zero")
    else:
        cmd.amount = amounts[0]

    modes = {code for pattern, code in MODES if re.search(pattern, rest, re.I)}
    if len(modes) > 1:
        cmd.problems.append("more than one payment mode; say it again with one mode")
    elif modes:
        cmd.mode = modes.pop()
    else:
        cmd.mode = "cash"
        cmd.assumptions.append("no mode said, so cash")
    return cmd
