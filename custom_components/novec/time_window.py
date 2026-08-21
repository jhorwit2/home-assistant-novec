"""Time-window construction matching NOVEC SmartHub Usage Explorer."""

from __future__ import annotations

from datetime import datetime, timedelta


def usage_query_window(now: datetime, lookback: timedelta) -> tuple[datetime, datetime]:
    """Return the completed multi-day window expected by SmartHub.

    SmartHub may return an empty completed response when a request ends at the
    current instant. Its Usage Explorer instead queries through 23:59 local
    time, so mirror that behavior and let SmartHub return available intervals.
    """
    end = now.replace(hour=23, minute=59, second=0, microsecond=0)
    return end - lookback + timedelta(minutes=1), end
