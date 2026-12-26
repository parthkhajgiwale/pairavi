"""'Today' in India. Court dates are Indian calendar dates, whatever the server's clock says."""

from datetime import date, datetime, timedelta, timezone

IST = timezone(timedelta(hours=5, minutes=30))  # India has no daylight saving


def today_ist() -> date:
    """FastAPI dependency, so tests can pin the date with app.dependency_overrides."""
    return datetime.now(IST).date()
