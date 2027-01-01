"""Tests of the rate table against NOVEC's own bill examples."""

from datetime import UTC, datetime, timedelta

import pytest

from custom_components.novec.const import UTILITY_TIME_ZONE
from custom_components.novec.rates import hourly_cost


def month_cost(schedule: str, year: int, month: int, kwh: float) -> float:
    """Return the cost of a month in which kwh were used evenly."""
    start = datetime(year, month, 1, tzinfo=UTILITY_TIME_ZONE).timestamp()
    end = datetime(
        year + month // 12, month % 12 + 1, 1, tzinfo=UTILITY_TIME_ZONE
    ).timestamp()
    hours = int((end - start) / 3600)
    first = datetime.fromtimestamp(start, UTC)
    return sum(
        hourly_cost(schedule, first + timedelta(hours=n), kwh / hours)
        for n in range(hours)
    )


@pytest.mark.parametrize(
    ("month", "bill"),
    # https://www.novec.com/About_NOVEC/November-2026-Rate-Changes.cfm
    [(3, 145.29), (10, 145.29), (11, 158.64), (12, 158.64)],
)
def test_matches_published_bills(month: int, bill: float) -> None:
    assert month_cost("r_1", 2026, month, 1000) == pytest.approx(bill, abs=0.005)


def test_ev_schedule_has_cheaper_nights() -> None:
    def rate(hour: int) -> float:
        start = datetime(2026, 12, 1, hour, tzinfo=UTILITY_TIME_ZONE)
        return hourly_cost("r_1_ev", start, 1) - hourly_cost("r_1_ev", start, 0)

    assert [rate(hour) for hour in (5, 6, 22, 23)] == pytest.approx(
        [0.09886, 0.1526, 0.1526, 0.09886]
    )


def test_unknown_rates_have_no_cost() -> None:
    start = datetime(2025, 12, 31, 23, tzinfo=UTILITY_TIME_ZONE)
    assert hourly_cost("r_1", start, 1) is None
