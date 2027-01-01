"""Tests for SmartHub response parsing."""

from __future__ import annotations

from datetime import UTC, date, datetime, timedelta
from typing import Any

import pytest

from custom_components.novec.const import UTILITY_TIME_ZONE
from custom_components.novec.parser import (
    DiscoveredAccount,
    NovecApiError,
    NovecDataPendingError,
    parse_accounts_response,
    parse_usage_response,
)
from custom_components.novec.time_window import usage_query_window


def label(*clock: int) -> int:
    """Encode a local clock time the way SmartHub does."""
    return int(datetime(*clock, tzinfo=UTC).timestamp() * 1000)


def response(
    *series: dict[str, Any], meters: list[dict[str, Any]] | None = None
) -> dict:
    section = {"type": "USAGE", "series": list(series), "meters": meters or []}
    return {"status": "COMPLETE", "data": {"ELECTRIC": [section]}}


def parse(payload: dict) -> list:
    return parse_usage_response(payload, UTILITY_TIME_ZONE)


def test_converts_local_clock_timestamps() -> None:
    points = [
        {"x": label(2024, 1, 1, 0, 0), "y": 1.25},
        {"x": label(2024, 1, 1, 0, 15), "y": 0.75},
    ]
    intervals = parse(response({"name": "a", "data": points}))
    assert [i.start for i in intervals] == [
        datetime(2024, 1, 1, 5, 0, tzinfo=UTC),
        datetime(2024, 1, 1, 5, 15, tzinfo=UTC),
    ]
    assert intervals[0].duration == timedelta(minutes=15)
    assert intervals[0].average_power_w == 5000


def test_gap_does_not_stretch_an_interval() -> None:
    points = [
        {"x": label(2024, 1, 1, 0, 0), "y": 1},
        {"x": label(2024, 1, 1, 0, 15), "y": 1},
        {"x": label(2024, 1, 1, 6, 0), "y": 1},
    ]
    intervals = parse(response({"name": "a", "data": points}))
    assert {i.duration for i in intervals} == {timedelta(minutes=15)}


def test_repeated_point_counts_once() -> None:
    points = [
        {"x": label(2024, 1, 1, 0, 0), "y": 1},
        {"x": label(2024, 1, 1, 0, 0), "y": 2},
    ]
    assert [i.energy_kwh for i in parse(response({"name": "a", "data": points}))] == [2]


def test_clocks_going_back_keeps_both_hours() -> None:
    points = [{"x": label(2026, 11, 1, 1, 0), "y": y} for y in (1, 2)]
    intervals = parse(response({"name": "a", "data": points}))
    assert [(i.start.hour, i.energy_kwh) for i in intervals] == [(5, 1), (6, 2)]


def test_clocks_going_forward_drops_the_skipped_hour() -> None:
    points = [{"x": label(2026, 3, 8, hour, 0), "y": hour} for hour in (1, 2, 3)]
    intervals = parse(response({"name": "a", "data": points}))
    assert [(i.start.hour, i.energy_kwh) for i in intervals] == [(6, 1), (7, 3)]


def test_returned_and_net_energy_is_not_consumption() -> None:
    point = [{"x": label(2024, 1, 1), "y": 1}]
    payload = response(
        *({"name": name, "data": point} for name in ("in", "out", "net")),
        meters=[
            {"seriesId": "in", "flowDirection": "FORWARD"},
            {"seriesId": "out", "flowDirection": "RETURN"},
            {"seriesId": "net", "flowDirection": "NET"},
        ],
    )
    assert len(parse(payload)) == 1


def test_daily_totals_are_not_hours() -> None:
    points = [{"x": label(2024, 1, day), "y": 40} for day in (1, 2)]
    assert parse(response({"name": "a", "data": points})) == []


def test_status() -> None:
    with pytest.raises(NovecDataPendingError):
        parse({"status": "PENDING"})
    with pytest.raises(NovecApiError, match="FAILED"):
        parse({"status": "FAILED"})
    assert parse({"status": "COMPLETE", "data": None}) == []


@pytest.mark.parametrize(
    "payload",
    [
        {
            "accounts": [
                {
                    "accountNumber": "0012345",
                    "serviceLocations": [{"id": 11}, {"id": 12}],
                }
            ]
        },
        [
            {
                "account": "0012345",
                "serviceLocationIdToServiceLocationSummary": {
                    "11": {"id": {"serviceLocation": "11", "srvLocNbr": "11"}},
                    "12": {"id": {"serviceLocation": "12", "srvLocNbr": "12"}},
                },
            }
        ],
    ],
)
def test_discovers_accounts(payload: Any) -> None:
    assert parse_accounts_response(payload) == [
        DiscoveredAccount("0012345", "11"),
        DiscoveredAccount("0012345", "12"),
    ]


def test_usage_window_covers_whole_local_days() -> None:
    start, end = usage_query_window(date(2026, 10, 30), date(2026, 11, 2))
    assert start.isoformat() == "2026-10-30T00:00:00-04:00"
    assert end.isoformat() == "2026-11-02T23:59:00-05:00"
