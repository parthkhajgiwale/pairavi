"""Office file numbers: CODE/YEAR/NNNN, one series per office, restarting each year (FR-CAS-03).

Pure functions only (no database), so they are easy to test.
"""

import re
from datetime import datetime, timedelta, timezone

IST = timezone(timedelta(hours=5, minutes=30))  # India has no daylight saving
CODE_RE = re.compile(r"^[A-Z0-9]{2,10}$")


def clean_code(code: str) -> str:
    c = (code or "").strip().upper()
    if not CODE_RE.fullmatch(c):
        raise ValueError("office code must be 2 to 10 capital letters or digits, e.g. ABC")
    return c


def ist_year(moment: datetime) -> int:
    """The calendar year in India, which decides which numbering series a case belongs to."""
    return moment.astimezone(IST).year


def format_file_no(code: str, year: int, number: int) -> str:
    return f"{code}/{year}/{number:04d}"


def like_escape(word: str) -> str:
    """Make user text safe inside a LIKE pattern so '%' and '_' are matched literally."""
    return word.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")


def file_no_pattern(q: str) -> tuple[str, bool] | None:
    """Turn what someone types into a file-number match: (pattern, is_exact_match).

    '14'             -> any code, any year, number 0014        (LIKE '%/%/0014')
    '2026/0014'      -> any code, year 2026, number 0014       (LIKE '%/2026/0014')
    'ABC/2026/0014'  -> exactly that number
    Spaces and dashes count as slashes. Returns None if the text is not a file number.
    """
    cleaned = re.sub(r"[\s\-]+", "/", (q or "").strip().upper()).strip("/")
    parts = cleaned.split("/") if cleaned else []
    if len(parts) == 1 and parts[0].isdigit() and int(parts[0]) > 0:
        return f"%/%/{int(parts[0]):04d}", False
    if len(parts) == 2 and re.fullmatch(r"\d{4}", parts[0]) and parts[1].isdigit():
        return f"%/{parts[0]}/{int(parts[1]):04d}", False
    if (
        len(parts) == 3
        and CODE_RE.fullmatch(parts[0])
        and re.fullmatch(r"\d{4}", parts[1])
        and parts[2].isdigit()
    ):
        return format_file_no(parts[0], int(parts[1]), int(parts[2])), True
    return None
