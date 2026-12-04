"""Wall-clock time in Europe/Rome, the only time zone of the project.

Schedule times travel as naive 'YYYY-MM-DDTHH:MM' strings in this zone (no offset),
which is also the easiest format for the LLM to produce. Needs the tzdata package
in slim images.
"""
from datetime import datetime
from zoneinfo import ZoneInfo

TIMEZONE = ZoneInfo("Europe/Rome")
FMT = "%Y-%m-%dT%H:%M"


def now():
    """Current Rome time, naive, to the minute."""
    return datetime.now(TIMEZONE).replace(tzinfo=None, second=0, microsecond=0)


def parse(value):
    """'2026-12-04T08:00' or '2026-12-04' -> naive Rome datetime, to the minute.
    A value with an offset (Z, +01:00) is converted to Rome time first."""
    try:
        dt = datetime.fromisoformat(value)
    except (TypeError, ValueError):
        raise ValueError(f"'{value}' is not a date-time, expected YYYY-MM-DDTHH:MM (Europe/Rome)")
    if dt.tzinfo is not None:
        dt = dt.astimezone(TIMEZONE).replace(tzinfo=None)
    return dt.replace(second=0, microsecond=0)


def fmt(dt):
    return dt.strftime(FMT)
