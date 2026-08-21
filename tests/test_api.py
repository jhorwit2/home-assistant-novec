"""Tests for SmartHub response parsing without a Home Assistant runtime."""

from __future__ import annotations

import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

import importlib.util

TIME_WINDOW_PATH = (
    Path(__file__).parents[1] / "custom_components" / "novec" / "time_window.py"
)
TIME_WINDOW_SPEC = importlib.util.spec_from_file_location("novec_time_window", TIME_WINDOW_PATH)
assert TIME_WINDOW_SPEC and TIME_WINDOW_SPEC.loader
novec_time_window = importlib.util.module_from_spec(TIME_WINDOW_SPEC)
sys_modules = __import__("sys").modules
sys_modules[TIME_WINDOW_SPEC.name] = novec_time_window
TIME_WINDOW_SPEC.loader.exec_module(novec_time_window)
usage_query_window = novec_time_window.usage_query_window

PARSER_PATH = Path(__file__).parents[1] / "custom_components" / "novec" / "parser.py"
SPEC = importlib.util.spec_from_file_location("novec_parser", PARSER_PATH)
assert SPEC and SPEC.loader
novec_parser = importlib.util.module_from_spec(SPEC)
sys_modules = __import__("sys").modules
sys_modules[SPEC.name] = novec_parser
SPEC.loader.exec_module(novec_parser)

from novec_parser import (
    DiscoveredAccount,
    NovecDataPendingError,
    UsageInterval,
    parse_accounts_response,
    parse_usage_response,
)


class TestSmartHubResponseParser(unittest.TestCase):
    """Verify conversion of SmartHub usage response data."""

    def test_parses_usage_and_converts_local_clock_timestamps(self) -> None:
        """The response's pseudo-Unix timestamp becomes a UTC-aware datetime."""
        payload = {
            "status": "COMPLETE",
            "data": {
                "ELECTRIC": [
                    {
                        "type": "USAGE",
                        "series": [
                            {
                                "name": "Main meter",
                                "data": [
                                    {"x": 1_704_067_200_000, "y": 1.25},
                                    {"x": 1_704_068_100_000, "y": 0.75},
                                ],
                            }
                        ],
                    }
                ]
            },
        }

        intervals = parse_usage_response(payload, ZoneInfo("America/New_York"))

        self.assertEqual(len(intervals), 2)
        self.assertEqual(intervals[0].meter_id, "Main meter")
        self.assertEqual(intervals[0].energy_kwh, 1.25)
        self.assertEqual(intervals[0].average_power_w, 5000)
        self.assertEqual(intervals[0].start.isoformat(), "2024-01-01T05:00:00+00:00")
        self.assertEqual(intervals[0].end.isoformat(), "2024-01-01T05:15:00+00:00")

    def test_pending_response_is_retryable(self) -> None:
        """A pending SmartHub poll is distinguished from an empty response."""
        with self.assertRaises(NovecDataPendingError):
            parse_usage_response({"status": "PENDING"}, ZoneInfo("America/New_York"))

    def test_interval_key_distinguishes_meters(self) -> None:
        """Two meters at the same instant do not get de-duplicated together."""
        interval = UsageInterval(
            meter_id="meter-a",
            start=datetime(2024, 1, 1, tzinfo=timezone.utc),
            end=datetime(2024, 1, 1, tzinfo=timezone.utc) + timedelta(minutes=15),
            energy_kwh=1,
        )
        self.assertTrue(interval.key.startswith("meter-a:"))

    def test_extracts_nested_account_service_locations(self) -> None:
        """An account response supports discovery without manual IDs."""
        accounts = parse_accounts_response(
            {
                "accounts": [
                    {
                        "accountNumber": "0012345",
                        "serviceLocations": [{"id": 11}, {"id": 12}],
                    }
                ]
            }
        )

        self.assertEqual(
            accounts,
            [
                DiscoveredAccount("0012345", "11"),
                DiscoveredAccount("0012345", "12"),
            ],
        )

    def test_extracts_service_locations_from_verified_user_data_shape(self) -> None:
        """NOVEC's user-data endpoint supplies the needed account pairing."""
        accounts = parse_accounts_response(
            [
                {
                    "account": "0012345",
                    "serviceLocationIdToServiceLocationSummary": {
                        "11": {"id": {"serviceLocation": "11", "srvLocNbr": "11"}},
                        "12": {"id": {"serviceLocation": "12", "srvLocNbr": "12"}},
                    },
                }
            ]
        )

        self.assertEqual(
            accounts,
            [
                DiscoveredAccount("0012345", "11"),
                DiscoveredAccount("0012345", "12"),
            ],
        )

    def test_usage_window_ends_at_local_end_of_day(self) -> None:
        """SmartHub requests use a completed Usage Explorer-style time window."""
        start, end = usage_query_window(
            datetime(2026, 8, 21, 14, 30, tzinfo=timezone.utc), timedelta(days=10)
        )

        self.assertEqual(end, datetime(2026, 8, 21, 23, 59, tzinfo=timezone.utc))
        self.assertEqual(start, datetime(2026, 8, 12, 0, 0, tzinfo=timezone.utc))
