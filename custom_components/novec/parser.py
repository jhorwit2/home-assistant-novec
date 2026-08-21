"""Pure SmartHub response parsing helpers."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Any
from zoneinfo import ZoneInfo


class NovecApiError(Exception):
    """Base error raised while processing a NOVEC SmartHub response."""


class NovecDataPendingError(NovecApiError):
    """SmartHub accepted the request but has not prepared the data yet."""


@dataclass(frozen=True)
class DiscoveredAccount:
    """An electric account and SmartHub service location discovered after login."""

    account_number: str
    service_location: str

    @property
    def key(self) -> str:
        """Return a stable identifier for config-flow selection."""
        return f"{self.account_number}:{self.service_location}"


@dataclass(frozen=True)
class UsageInterval:
    """One energy interval returned by NOVEC SmartHub."""

    meter_id: str
    start: datetime
    end: datetime
    energy_kwh: float

    @property
    def key(self) -> str:
        """Return a stable key for de-duplicating a meter interval."""
        return f"{self.meter_id}:{int(self.start.timestamp())}"

    @property
    def average_power_w(self) -> float:
        """Return average power for this interval."""
        duration_hours = (self.end - self.start).total_seconds() / 3600
        if duration_hours <= 0:
            return 0
        return self.energy_kwh * 1000 / duration_hours


def parse_usage_response(
    payload: dict[str, Any], utility_timezone: ZoneInfo
) -> list[UsageInterval]:
    """Transform a completed SmartHub response into energy intervals.

    SmartHub encodes timestamps as Unix milliseconds in the utility's *local*
    time, rather than UTC. Treat the encoded clock time as a local NOVEC time
    before converting it to a true UTC-aware datetime.
    """
    if payload.get("status") != "COMPLETE":
        raise NovecDataPendingError("SmartHub usage data is pending")

    electric_data = payload.get("data", {}).get("ELECTRIC", [])
    if not isinstance(electric_data, list):
        raise NovecApiError("SmartHub response did not include electric data")

    intervals: list[UsageInterval] = []
    for section in electric_data:
        if section.get("type") != "USAGE":
            continue
        series_list = section.get("series", [])
        if not isinstance(series_list, list):
            continue
        for series_index, series in enumerate(series_list):
            meter_id = str(series.get("name") or f"meter_{series_index}")
            raw_points = series.get("data", [])
            points = [point for point in raw_points if _is_usage_point(point)]
            points.sort(key=lambda point: point["x"])
            for index, point in enumerate(points):
                start = _decode_local_timestamp(point["x"], utility_timezone)
                if index + 1 < len(points):
                    end = _decode_local_timestamp(points[index + 1]["x"], utility_timezone)
                else:
                    end = start + _interval_duration(points, index)
                intervals.append(
                    UsageInterval(
                        meter_id=meter_id,
                        start=start,
                        end=end,
                        energy_kwh=float(point["y"]),
                    )
                )

    if not intervals:
        raise NovecApiError("SmartHub returned no electric usage intervals")
    return intervals


def parse_accounts_response(payload: Any) -> list[DiscoveredAccount]:
    """Extract account/service-location pairs from SmartHub's account response.

    SmartHub has changed the surrounding account response over time, but the
    account and service-location fields are preserved. This parser accepts both
    the direct pair and a parent account with a nested service-location list.
    """
    accounts: dict[str, DiscoveredAccount] = {}
    for node in _walk_dicts(payload):
        account_number = _string_value(
            node, "accountNumber", "account_number", "account", "acctNbr"
        )
        service_location = _string_value(
            node,
            "serviceLocationNumber",
            "service_location_number",
            "serviceLocation",
            "srvLoc",
        )
        if account_number and service_location:
            account = DiscoveredAccount(account_number, service_location)
            accounts[account.key] = account

        if account_number:
            locations = node.get("serviceLocations")
            if isinstance(locations, list):
                for location in locations:
                    if not isinstance(location, dict):
                        continue
                    service_location = _string_value(
                        location,
                        "serviceLocationNumber",
                        "service_location_number",
                        "serviceLocation",
                        "srvLoc",
                        "id",
                    )
                    if service_location:
                        account = DiscoveredAccount(account_number, service_location)
                        accounts[account.key] = account
            for location_map_key in (
                "serviceLocationIdToServiceLocationSummary",
                "serviceLocationToUserDataServiceLocationSummaries",
            ):
                location_map = node.get(location_map_key)
                if not isinstance(location_map, dict):
                    continue
                for map_key, summary in location_map.items():
                    summaries = summary if isinstance(summary, list) else [summary]
                    for location_summary in summaries:
                        if not isinstance(location_summary, dict):
                            continue
                        location_id = location_summary.get("id")
                        service_location = (
                            _string_value(
                                location_id,
                                "serviceLocation",
                                "srvLocNbr",
                                "serviceLocationNumber",
                            )
                            if isinstance(location_id, dict)
                            else None
                        )
                        service_location = service_location or str(map_key)
                        account = DiscoveredAccount(account_number, service_location)
                        accounts[account.key] = account
    return list(accounts.values())


def _is_usage_point(point: Any) -> bool:
    """Return whether a value has a valid SmartHub x/y usage pair."""
    return (
        isinstance(point, dict)
        and isinstance(point.get("x"), (int, float))
        and isinstance(point.get("y"), (int, float))
        and point["y"] >= 0
    )


def _walk_dicts(value: Any) -> list[dict[str, Any]]:
    """Return dictionaries at every level of an API response."""
    if isinstance(value, list):
        return [node for item in value for node in _walk_dicts(item)]
    if not isinstance(value, dict):
        return []
    return [value, *[node for item in value.values() for node in _walk_dicts(item)]]


def _string_value(node: dict[str, Any], *keys: str) -> str | None:
    """Return the first non-empty scalar value for the supplied key aliases."""
    for key in keys:
        value = node.get(key)
        if isinstance(value, (str, int)) and str(value):
            return str(value)
    return None


def _decode_local_timestamp(value: int | float, utility_timezone: ZoneInfo) -> datetime:
    """Decode SmartHub's incorrectly-local Unix timestamp."""
    encoded_clock = datetime.fromtimestamp(value / 1000, tz=timezone.utc)
    return encoded_clock.replace(tzinfo=None).replace(tzinfo=utility_timezone).astimezone(timezone.utc)


def _interval_duration(points: list[dict[str, Any]], index: int) -> timedelta:
    """Infer an interval duration, using fifteen minutes for a single point."""
    if index > 0:
        milliseconds = points[index]["x"] - points[index - 1]["x"]
        if milliseconds > 0:
            return timedelta(milliseconds=milliseconds)
    return timedelta(minutes=15)
