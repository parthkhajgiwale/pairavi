"""Office file-number logic. No database needed."""

from datetime import UTC, datetime

import pytest

from pairavi.cases.fileno import (
    clean_code,
    file_no_pattern,
    format_file_no,
    ist_year,
    like_escape,
)


def test_format() -> None:
    assert format_file_no("ABC", 2026, 14) == "ABC/2026/0014"
    assert format_file_no("DBP", 2026, 12345) == "DBP/2026/12345"


@pytest.mark.parametrize("good", ["AB", "abc", " dbp ", "A1B2C3D4E5"])
def test_clean_code_accepts(good: str) -> None:
    assert clean_code(good) == good.strip().upper()


@pytest.mark.parametrize("bad", ["", "A", "ABCDEFGHIJK", "AB-C", "AB C", "AB/C", "अब"])
def test_clean_code_rejects(bad: str) -> None:
    with pytest.raises(ValueError):
        clean_code(bad)


def test_search_patterns() -> None:
    assert file_no_pattern("14") == ("%/%/0014", False)
    assert file_no_pattern("2026/0014") == ("%/2026/0014", False)
    assert file_no_pattern("2026 0014") == ("%/2026/0014", False)
    assert file_no_pattern("2026-14") == ("%/2026/0014", False)
    assert file_no_pattern("abc/2026/0014") == ("ABC/2026/0014", True)
    assert file_no_pattern("ABC-2026-14") == ("ABC/2026/0014", True)


@pytest.mark.parametrize("text", ["", "0", "ramesh", "ABC/26/0014", "A/2026/1", "1/2/3/4", "%"])
def test_non_file_numbers_are_not_matched(text: str) -> None:
    assert file_no_pattern(text) is None


def test_like_escape_makes_wildcards_literal() -> None:
    assert like_escape("100%_sure\\") == "100\\%\\_sure\\\\"


def test_numbering_year_is_the_indian_calendar_year() -> None:
    # 31 Dec 2026, 20:00 UTC is already 1 Jan 2027 in India
    assert ist_year(datetime(2026, 12, 31, 20, 0, tzinfo=UTC)) == 2027
    assert ist_year(datetime(2026, 12, 31, 10, 0, tzinfo=UTC)) == 2026
