"""Pure SmartHub response parsing helpers."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from itertools import pairwise
import logging
from typing import Any
from zoneinfo import ZoneInfo

_LOGGER = logging.getLogger(__name__)

HOUR = timedelta(hours=1)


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

    start: datetime
    duration: timedelta
    energy_kwh: float

    @property
    def average_power_w(self) -> float:
        """Return average power for this interval."""
        return self.energy_kwh * 1000 / (self.duration / HOUR)


def parse_usage_response(
    payload: Any, utility_timezone: ZoneInfo
) -> list[UsageInterval]:
    """Transform a completed SmartHub response into energy intervals.

    The result is ordered by time and can hold several intervals with the same
    start, one for each meter.
    """
    if not isinstance(payload, dict):
        raise NovecApiError("unexpected usage response")
    status = payload.get("status")
    if status in ("FAILED", "ERROR"):
        raise NovecApiError(f"usage request ended with status {status}")
    if status != "COMPLETE":
        raise NovecDataPendingError("SmartHub usage data is pending")

    electric_data = (payload.get("data") or {}).get("ELECTRIC") or []
    if not isinstance(electric_data, list):
        raise NovecApiError("SmartHub response did not include electric data")

    _LOGGER.debug(
        "SmartHub returned %s", [section.get("type") for section in electric_data]
    )
    intervals: list[UsageInterval] = []
    for section in electric_data:
        if section.get("type") != "USAGE":
            continue
        for series in _consumption_series(section):
            intervals.extend(_parse_series(series, utility_timezone))
    return sorted(intervals, key=lambda interval: interval.start)


def _consumption_series(section: dict[str, Any]) -> list[dict[str, Any]]:
    """Return the series that measure energy taken from the grid.

    A solar account also has series for returned and net energy. Adding those
    to the consumption would count the same energy twice.
    """
    flows: dict[Any, str] = {}
    for meter in section.get("meters") or []:
        flow = str(meter.get("flowDirection") or "").upper()
        flows[meter.get("seriesId")] = flow
        flows[(meter.get("meterNumber"), meter.get("channel"))] = flow

    with_flow = []
    for series in section.get("series") or []:
        flow = flows.get(series.get("name"))
        if flow is None:
            flow = flows.get((series.get("meterNumber"), series.get("channel")), "")
        with_flow.append((flow, series))

    if any(flow == "FORWARD" for flow, _ in with_flow):
        return [series for flow, series in with_flow if flow in ("FORWARD", "")]
    return [series for flow, series in with_flow if flow not in ("RETURN", "REVERSE")]


def _parse_series(
    series: dict[str, Any], utility_timezone: ZoneInfo
) -> list[UsageInterval]:
    """Parse the points of one meter."""
    points = [point for point in series.get("data") or [] if _is_usage_point(point)]
    points.sort(key=lambda point: point["x"])
    labels = sorted({point["x"] for point in points})
    # The shortest step is the meter's resolution. A longer one is a gap.
    duration = min(
        (timedelta(milliseconds=after - before) for before, after in pairwise(labels)),
        default=timedelta(minutes=15),
    )
    if duration > HOUR:
        _LOGGER.debug("Ignoring a usage series with a resolution of %s", duration)
        return []

    by_start: dict[datetime, UsageInterval] = {}
    for point in points:
        start = _decode_local_timestamp(point["x"], utility_timezone)
        if start is None:
            continue
        if start in by_start:
            # When clocks go back, a local time happens twice. Outside that hour
            # both folds are the same instant and the repeated point replaces.
            start = _decode_local_timestamp(point["x"], utility_timezone, fold=1)
        by_start[start] = UsageInterval(start, duration, float(point["y"]))
    return list(by_start.values())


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


def _decode_local_timestamp(
    value: int | float, utility_timezone: ZoneInfo, fold: int = 0
) -> datetime | None:
    """Decode a SmartHub timestamp, or return None if that time never happened.

    SmartHub encodes the utility's *local* clock time as if it were UTC. The
    hour that is skipped when clocks go forward has no matching instant.
    """
    clock = datetime.fromtimestamp(value / 1000, tz=UTC).replace(tzinfo=None)
    instant = clock.replace(tzinfo=utility_timezone, fold=fold).astimezone(UTC)
    if instant.astimezone(utility_timezone).replace(tzinfo=None) != clock:
        return None
    return instant
