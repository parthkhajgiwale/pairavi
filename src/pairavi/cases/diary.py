"""Diary logic with no database: which dates a view covers, and how rows are grouped."""

from collections.abc import Sequence
from datetime import date, timedelta
from typing import Any, Literal

View = Literal["today", "tomorrow", "week", "month", "range"]
MAX_RANGE_DAYS = 366


def diary_window(
    view: View, today: date, start: date | None, end: date | None
) -> tuple[date, date]:
    """The first and last date a diary view covers (both included).

    today / tomorrow: one day.   week: today and the next 6 days.
    month: from today to the last day of this month (a diary looks forward).
    range: exactly the dates given.
    """
    if view == "range":
        if start is None or end is None:
            raise ValueError("view=range needs both start and end")
        if end < start:
            raise ValueError("end cannot be before start")
        if (end - start).days >= MAX_RANGE_DAYS:
            raise ValueError(f"a diary range can cover at most {MAX_RANGE_DAYS} days")
        return start, end
    if start is not None or end is not None:
        raise ValueError("start and end are only used with view=range")
    if view == "today":
        return today, today
    if view == "tomorrow":
        return today + timedelta(days=1), today + timedelta(days=1)
    if view == "week":
        return today, today + timedelta(days=6)
    month_end = (today.replace(day=28) + timedelta(days=4)).replace(day=1) - timedelta(days=1)
    return today, month_end


def parties_title(parties: Sequence[dict[str, Any]]) -> str:
    """'Ramesh Verma Vs Suresh Patel'; with several on a side: 'Ramesh Verma & others'."""

    def side(n: int) -> str:
        names = [p["name"] for p in parties if p["side"] == n]
        if not names:
            return ""
        return names[0] if len(names) == 1 else f"{names[0]} & others"

    a, b = side(1), side(2)
    return f"{a} Vs {b}" if a and b else (a or b)


def group_days(rows: Sequence[dict[str, Any]]) -> list[dict[str, Any]]:
    """Group rows (already sorted by date, then court) into days, each with courts."""
    days: list[dict[str, Any]] = []
    for row in rows:
        if not days or days[-1]["date"] != row["next_date"]:
            days.append({"date": row["next_date"], "courts": []})
        courts = days[-1]["courts"]
        if not courts or courts[-1]["court"] != row["court"]:
            courts.append({"court": row["court"], "cases": []})
        courts[-1]["cases"].append(row)
    return days
