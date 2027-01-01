"""Time-window construction matching NOVEC SmartHub Usage Explorer."""

from __future__ import annotations

from datetime import date, datetime, time

from .const import UTILITY_TIME_ZONE


def usage_query_window(first_day: date, last_day: date) -> tuple[datetime, datetime]:
    """Return the instants that cover whole local days.

    SmartHub may return an empty completed response when a request ends at the
    current instant. Its Usage Explorer instead queries through 23:59 local
    time, so mirror that behavior and let SmartHub return available intervals.
    """
    return (
        datetime.combine(first_day, time(0, 0), UTILITY_TIME_ZONE),
        datetime.combine(last_day, time(23, 59), UTILITY_TIME_ZONE),
    )
