"""Tests of pricing usage from bills. All bills are invented."""

from datetime import UTC, date, datetime, timedelta

import pytest

from custom_components.novec.billing import (
    Bill,
    merge_bills,
    parse_bills_response,
    price_usage,
)
from custom_components.novec.const import UTILITY_TIME_ZONE
from custom_components.novec.parser import NovecApiError

from .conftest import LOCATION, make_bill


def usage_between(first: date, end: date, kwh: float = 2.0) -> dict[datetime, float]:
    """Return the same usage for every hour between two local midnights."""
    start, stop = (
        datetime(day.year, day.month, day.day, tzinfo=UTILITY_TIME_ZONE).astimezone(UTC)
        for day in (first, end)
    )
    hours = int((stop - start) / timedelta(hours=1))
    return {start + timedelta(hours=n): kwh for n in range(hours)}


def total(costs: dict[datetime, float], first: date, end: date) -> float:
    return sum(
        cost
        for start, cost in costs.items()
        if first <= start.astimezone(UTILITY_TIME_ZONE).date() < end
    )


def test_parses_what_was_billed() -> None:
    first, second = date(2026, 3, 9), date(2026, 4, 8)
    payload = [{"billOverviews": [make_bill(first, second, 900, 130.0)]}]
    assert parse_bills_response(payload, LOCATION) == [Bill(first, second, 900, 130.0)]
    assert parse_bills_response(payload, "unknown") == []
    assert parse_bills_response([], LOCATION) == []
    with pytest.raises(NovecApiError):
        parse_bills_response({"error": "x"}, LOCATION)


def test_a_corrected_bill_replaces_the_first_one() -> None:
    first, second = date(2026, 3, 9), date(2026, 4, 8)
    overviews = [
        make_bill(first, second, 800, 120.0, billed=2),
        make_bill(first, second, 900, 130.0, billed=1),
    ]
    [bill] = parse_bills_response([{"billOverviews": overviews}], LOCATION)
    assert bill.amount == 120.0
    assert merge_bills([Bill(first, second, 1, 1)], [bill]) == [bill]
    assert Bill.from_dict(bill.as_dict()) == bill


def test_every_bill_is_matched_exactly() -> None:
    # Includes the end of daylight saving time and a rate change.
    days = [date(2026, 9, 9), date(2026, 10, 8), date(2026, 11, 9), date(2026, 12, 10)]
    bills = [
        Bill(begin, end, 1500, amount)
        for begin, end, amount in zip(days, days[1:], (200.0, 230.0, 240.0))
    ]
    costs = price_usage(usage_between(days[0], days[-1]), "r_1", bills)
    for bill in bills:
        assert total(costs, bill.read_from, bill.read_to) == pytest.approx(bill.amount)


def test_partly_stored_period_gets_part_of_the_bill() -> None:
    bill = Bill(date(2026, 4, 1), date(2026, 5, 1), 1440, 200.0)
    usage = usage_between(date(2026, 4, 16), date(2026, 5, 1))
    assert sum(price_usage(usage, "r_1", [bill]).values()) == pytest.approx(100.0)


def test_billed_usage_without_known_rates() -> None:
    bill = Bill(date(2025, 4, 1), date(2025, 5, 1), 1440, 200.0)
    usage = usage_between(date(2025, 4, 1), date(2025, 5, 3))
    costs = price_usage(usage, "r_1", [bill])
    assert sum(costs.values()) == pytest.approx(200.0)
    assert len(costs) == 30 * 24


def test_implausible_bill_is_ignored(caplog: pytest.LogCaptureFixture) -> None:
    bill = Bill(date(2026, 4, 1), date(2026, 5, 1), 1440, 2000.0)
    usage = usage_between(date(2026, 4, 1), date(2026, 5, 1))
    assert price_usage(usage, "r_1", [bill]) == price_usage(usage, "r_1", [])
    assert "Ignoring the NOVEC bill" in caplog.text


def test_open_period_uses_its_latest_rates() -> None:
    first, second, today = date(2026, 9, 9), date(2026, 10, 9), date(2026, 11, 3)
    usage = usage_between(first, today)
    plain = total(price_usage(usage, "r_1", []), first, second)
    costs = price_usage(usage, "r_1", [Bill(first, second, 1440, plain)])
    october, november = (
        costs[datetime(2026, month, day, 17, tzinfo=UTC)]
        for month, day in ((10, 20), (11, 2))
    )
    # Only the share of the service charge differs, by the length of the month.
    assert october == pytest.approx(november, abs=0.002)
