"""Diary date windows, titles and grouping. No database needed."""

from datetime import date

import pytest

from pairavi.cases.diary import diary_window, group_days, parties_title

WED = date(2026, 12, 23)


def test_windows() -> None:
    assert diary_window("today", WED, None, None) == (WED, WED)
    assert diary_window("tomorrow", WED, None, None) == (date(2026, 12, 24), date(2026, 12, 24))
    assert diary_window("week", WED, None, None) == (WED, date(2026, 12, 29))
    assert diary_window("month", WED, None, None) == (WED, date(2026, 12, 31))
    assert diary_window("range", WED, date(2027, 1, 1), date(2027, 1, 31)) == (
        date(2027, 1, 1),
        date(2027, 1, 31),
    )


@pytest.mark.parametrize(
    ("today", "month_end"),
    [
        (date(2026, 2, 10), date(2026, 2, 28)),
        (date(2028, 2, 10), date(2028, 2, 29)),  # leap year
        (date(2026, 4, 30), date(2026, 4, 30)),
        (date(2026, 12, 31), date(2026, 12, 31)),
        (date(2026, 1, 31), date(2026, 1, 31)),
    ],
)
def test_month_window_ends_on_the_last_day(today: date, month_end: date) -> None:
    assert diary_window("month", today, None, None) == (today, month_end)


def test_invalid_windows() -> None:
    bad = [
        ("range", None, None),
        ("range", date(2026, 12, 1), None),
        ("range", date(2026, 12, 10), date(2026, 12, 1)),
        ("range", date(2026, 1, 1), date(2027, 1, 2)),  # 367 days
        ("today", date(2026, 12, 1), None),
        ("week", None, date(2026, 12, 9)),
    ]
    for view, start, end in bad:
        with pytest.raises(ValueError):
            diary_window(view, WED, start, end)  # type: ignore[arg-type]
    diary_window("range", WED, date(2026, 1, 1), date(2027, 1, 1))  # exactly 366 days: allowed


def test_parties_title() -> None:
    one = [{"side": 1, "name": "A"}, {"side": 2, "name": "B"}]
    assert parties_title(one) == "A Vs B"
    many = [{"side": 1, "name": "A"}, {"side": 1, "name": "C"}, {"side": 2, "name": "B"}]
    assert parties_title(many) == "A & others Vs B"
    assert parties_title([{"side": 2, "name": "B"}]) == "B"
    assert parties_title([]) == ""


def test_group_days_keeps_order() -> None:
    d1, d2 = date(2026, 12, 23), date(2026, 12, 24)
    rows = [
        {"next_date": d1, "court": "C1", "n": 1},
        {"next_date": d1, "court": "C1", "n": 2},
        {"next_date": d1, "court": "C2", "n": 3},
        {"next_date": d2, "court": "C1", "n": 4},
    ]
    days = group_days(rows)
    assert [d["date"] for d in days] == [d1, d2]
    assert [c["court"] for c in days[0]["courts"]] == ["C1", "C2"]
    assert [r["n"] for r in days[0]["courts"][0]["cases"]] == [1, 2]
    assert group_days([]) == []
