"""Understanding 'file 14, 5000 fee received by UPI' (no database, nothing is saved)."""

from datetime import date
from decimal import Decimal

import pytest

from pairavi.fees.parse import parse_fee_command

TODAY = date(2026, 12, 23)


def cmd(text: str):  # type: ignore[no-untyped-def]
    return parse_fee_command(text, TODAY)


def test_the_standard_sentence() -> None:
    c = cmd("फाइल 14 में आज 5000 फीस मिली UPI से")
    assert (c.intent, c.file_query, c.amount, c.mode, c.paid_on) == (
        "add", "14", Decimal(5000), "upi", TODAY,
    )  # fmt: skip
    assert c.problems == [] and c.assumptions == []


@pytest.mark.parametrize(
    ("said", "file_query", "amount", "mode"),
    [
        ("file 14 fee received Rs 5,000 cash", "14", 5000, "cash"),
        ("फाइल नंबर 2026/0014 में 12,500 रुपये फीस मिली चेक से", "2026/0014", 12500, "cheque"),
        (
            "फाइल नंबर ABC/2026/0014 में फीस प्राप्त ₹ 7500 बैंक ट्रांसफर",
            "ABC/2026/0014",
            7500,
            "bank_transfer",
        ),
        ("फाइल 3 की फीस पाँच हजार मिली नकद", "3", 5000, "cash"),
        ("फाइल 3 की फीस दो लाख प्राप्त हुई यूपीआई से", "3", 200000, "upi"),
        ("फाइल 3 में पचास हजार रुपये फीस जमा हुई", "3", 50000, "cash"),
        ("file 7 fee received 2 lakh by NEFT", "7", 200000, "bank_transfer"),
        ("फाइल 7 फीस मिली 1.5 लाख", "7", 150000, "cash"),
        ("फाइल 7 फीस मिली 25 हजार GPay से", "7", 25000, "upi"),
    ],
)
def test_forms_of_the_sentence(said: str, file_query: str, amount: int, mode: str) -> None:
    c = cmd(said)
    assert c.intent == "add" and c.problems == [], c.problems
    assert (c.file_query, c.amount, c.mode) == (file_query, Decimal(amount), mode)


def test_the_file_number_is_not_swallowed_into_the_amount() -> None:
    # the prototype read this as file 145000
    c = cmd("फाइल 14 5000 फीस मिली")
    assert (c.file_query, c.amount) == ("14", Decimal(5000))
    c = cmd("file 14 5000 fee received")
    assert (c.file_query, c.amount) == ("14", Decimal(5000))


def test_a_date_in_the_sentence_is_a_date_not_money() -> None:
    c = cmd("फाइल 14 में 12/12/2026 को 5000 फीस मिली")
    assert c.paid_on == date(2026, 12, 12) and c.amount == Decimal(5000) and c.problems == []
    c = cmd("file 14 fee received on 05-11-2026 Rs 3000")
    assert c.paid_on == date(2026, 11, 5) and c.amount == Decimal(3000)
    assert "not a real date" in " ".join(cmd("फाइल 14 में 31/02/2026 को 5000 फीस मिली").problems)


def test_dates_by_word() -> None:
    assert cmd("फाइल 14 में कल 5000 फीस मिली").paid_on == date(2026, 12, 22)
    assert any("yesterday" in a for a in cmd("फाइल 14 में कल 5000 फीस मिली").assumptions)
    assert cmd("फाइल 14 में आज 5000 फीस मिली").paid_on == TODAY
    c = cmd("फाइल 14 में 5000 फीस मिली")
    assert c.paid_on == TODAY and any("today" in a for a in c.assumptions)


def test_missing_or_ambiguous_parts_are_reported_not_guessed() -> None:
    assert "no amount found" in cmd("फाइल 14 में आज फीस मिली").problems
    assert any("more than one amount" in p for p in cmd("फाइल 14 में 5000 और 3000 फीस मिली").problems)
    assert any(
        "more than one payment mode" in p for p in cmd("फाइल 14 में 5000 फीस मिली UPI और चेक").problems
    )
    assert cmd("फाइल 14 में 0 फीस मिली").amount is None
    c = cmd("फाइल 14 में 5000 फीस मिली")
    assert c.mode == "cash" and any("cash" in a for a in c.assumptions)


def test_queries_and_other_sentences() -> None:
    q = cmd("फाइल 14 की फीस बताओ")
    assert (q.intent, q.file_query, q.amount) == ("query", "14", None)
    for other in ("आज की पेशी", "फाइल 14 खोलो", "5000 फीस मिली", "hello", "", "फाइल की फीस मिली"):
        assert cmd(other).intent == "none", other


def test_nothing_in_the_sentence_can_break_it() -> None:
    for hostile in ("फाइल " * 200 + "फीस मिली", "file 1" + "0" * 500 + " fee received", "9" * 400):
        parse_fee_command(hostile, TODAY)  # must simply return
