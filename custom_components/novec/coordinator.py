"""Data coordinator for NOVEC SmartHub."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import timedelta
import logging
from typing import Any
from zoneinfo import ZoneInfo

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import ConfigEntryAuthFailed
from homeassistant.helpers.storage import Store
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator, UpdateFailed
from homeassistant.util import dt as dt_util

from .api import NovecApiClient, NovecAuthenticationError
from .parser import NovecApiError, UsageInterval
from .time_window import usage_query_window
from .const import (
    DEFAULT_SCAN_INTERVAL,
    DOMAIN,
    LOOKBACK,
    SEEN_INTERVAL_RETENTION,
    STORAGE_VERSION,
)


@dataclass(frozen=True)
class NovecUsageData:
    """Data published to NOVEC entities."""

    total_kwh: float
    latest_interval: UsageInterval | None


class NovecDataUpdateCoordinator(DataUpdateCoordinator[NovecUsageData]):
    """Fetch and persist NOVEC SmartHub usage data."""

    def __init__(
        self, hass: HomeAssistant, entry: ConfigEntry, client: NovecApiClient
    ) -> None:
        super().__init__(
            hass,
            logger=logging.getLogger(__name__),
            name=DOMAIN,
            update_interval=DEFAULT_SCAN_INTERVAL,
        )
        self._client = client
        self._store = Store(hass, STORAGE_VERSION, f"{DOMAIN}.{entry.entry_id}")
        self._total_kwh = 0.0
        self._seen_intervals: dict[str, float] = {}
        self._timezone = ZoneInfo(hass.config.time_zone)

    async def async_load_cache(self) -> None:
        """Load the accumulated total and recent interval keys."""
        cached = await self._store.async_load()
        if not isinstance(cached, dict):
            return
        total = cached.get("total_kwh")
        seen = cached.get("seen_intervals")
        if isinstance(total, (int, float)) and total >= 0:
            self._total_kwh = float(total)
        if isinstance(seen, dict):
            self._seen_intervals = {
                str(key): float(timestamp)
                for key, timestamp in seen.items()
                if isinstance(timestamp, (int, float))
            }

    async def _async_update_data(self) -> NovecUsageData:
        """Fetch recent intervals and add only new data to the cumulative total."""
        now = dt_util.now()
        start, end = usage_query_window(now, LOOKBACK)
        try:
            intervals = await self._client.async_fetch_usage(start, end, self._timezone)
        except NovecAuthenticationError as err:
            raise ConfigEntryAuthFailed("NOVEC credentials were rejected") from err
        except NovecApiError as err:
            raise UpdateFailed(str(err)) from err

        latest_interval = max(intervals, key=lambda item: item.end)
        cache_changed = False
        for interval in sorted(intervals, key=lambda item: item.end):
            if interval.key in self._seen_intervals:
                continue
            self._total_kwh += interval.energy_kwh
            self._seen_intervals[interval.key] = interval.end.timestamp()
            cache_changed = True

        retention_cutoff = (now - SEEN_INTERVAL_RETENTION).timestamp()
        retained = {
            key: timestamp
            for key, timestamp in self._seen_intervals.items()
            if timestamp >= retention_cutoff
        }
        if len(retained) != len(self._seen_intervals):
            self._seen_intervals = retained
            cache_changed = True
        if cache_changed:
            await self._store.async_save(
                {
                    "total_kwh": round(self._total_kwh, 6),
                    "seen_intervals": self._seen_intervals,
                }
            )

        return NovecUsageData(
            total_kwh=round(self._total_kwh, 6), latest_interval=latest_interval
        )
