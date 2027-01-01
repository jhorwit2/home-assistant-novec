"""Data coordinator for NOVEC SmartHub."""

from __future__ import annotations

import asyncio
from dataclasses import dataclass
from datetime import date, datetime, timedelta
import logging
from typing import Any

from homeassistant.config_entries import ConfigEntry
from homeassistant.const import CONF_PASSWORD, CONF_USERNAME
from homeassistant.core import HomeAssistant, callback
from homeassistant.exceptions import ConfigEntryAuthFailed
from homeassistant.helpers.aiohttp_client import async_create_clientsession
from homeassistant.helpers.storage import Store
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator, UpdateFailed
from homeassistant.util import dt as dt_util

from .api import NovecApiClient, NovecAuthenticationError
from .billing import Bill, merge_bills
from .const import (
    BACKFILL_DAYS,
    BACKFILL_EMPTY_WINDOWS,
    BACKFILL_MAX_FAILURES,
    BACKFILL_PAUSE_SECONDS,
    BACKFILL_STORAGE_VERSION,
    BILLS_INTERVAL,
    BILLS_STORAGE_VERSION,
    CONF_ACCOUNT_NUMBER,
    CONF_RATE_SCHEDULE,
    CONF_SERVICE_LOCATION,
    DEFAULT_RATE_SCHEDULE,
    DOMAIN,
    FIRST_RETRY_DELAY,
    LOGIN_REJECTIONS_BEFORE_REAUTH,
    RATE_SCHEDULE_NONE,
    UPDATE_INTERVAL,
    UTILITY_TIME_ZONE,
    WINDOW_DAYS,
)
from .parser import NovecApiError, UsageInterval
from .statistics import (
    HourUsage,
    async_last_hour,
    async_store_cost,
    async_store_hours,
    consumption_metadata,
    cost_metadata,
    hourly_usage,
)

_LOGGER = logging.getLogger(__name__)

type NovecConfigEntry = ConfigEntry[NovecDataUpdateCoordinator]


@dataclass(frozen=True)
class NovecUsageData:
    """Data published to NOVEC entities."""

    latest_power_w: float
    latest_data: datetime


def backfill_store(hass: HomeAssistant, entry_id: str) -> Store[dict[str, Any]]:
    """Return the store that remembers how far back history was read."""
    return Store(hass, BACKFILL_STORAGE_VERSION, f"{DOMAIN}.{entry_id}.backfill")


def bills_store(hass: HomeAssistant, entry_id: str) -> Store[list[dict[str, Any]]]:
    """Return the store that keeps the bills for when SmartHub has no answer."""
    return Store(hass, BILLS_STORAGE_VERSION, f"{DOMAIN}.{entry_id}.bills")


class NovecDataUpdateCoordinator(DataUpdateCoordinator[NovecUsageData | None]):
    """Copy NOVEC SmartHub usage into Home Assistant's statistics."""

    config_entry: NovecConfigEntry

    def __init__(self, hass: HomeAssistant, entry: NovecConfigEntry) -> None:
        """Set up the coordinator for one service location."""
        super().__init__(
            hass,
            _LOGGER,
            config_entry=entry,
            name=DOMAIN,
            update_interval=UPDATE_INTERVAL,
        )
        self._client = NovecApiClient(
            session=async_create_clientsession(hass),
            username=entry.data[CONF_USERNAME],
            password=entry.data[CONF_PASSWORD],
            account_number=entry.data[CONF_ACCOUNT_NUMBER],
            service_location=entry.data[CONF_SERVICE_LOCATION],
        )
        self._metadata = consumption_metadata(
            entry.data[CONF_ACCOUNT_NUMBER], entry.data[CONF_SERVICE_LOCATION]
        )
        self._cost_metadata = cost_metadata(
            entry.data[CONF_ACCOUNT_NUMBER], entry.data[CONF_SERVICE_LOCATION]
        )
        self._rate_schedule: str = entry.options.get(
            CONF_RATE_SCHEDULE, DEFAULT_RATE_SCHEDULE
        )
        # Also price once after a start, in case the rates or options changed.
        self._cost_outdated = True
        self._bills: list[Bill] | None = None
        self._bills_read: datetime | None = None
        self._bills_store = bills_store(hass, entry.entry_id)
        self._backfill_store = backfill_store(hass, entry.entry_id)
        self._failures = 0
        self._login_rejections = 0

        @callback
        def _keep_polling() -> None:
            """Keep the statistics current even if every sensor is disabled."""

        self.async_add_listener(_keep_polling)

    async def _async_update_data(self) -> NovecUsageData:
        """Sync recent usage, then any history that is still missing."""
        today = dt_util.now(UTILITY_TIME_ZONE).date()
        recent_start = today - timedelta(days=WINDOW_DAYS - 1)
        try:
            # A SmartHub session ends long before the next sync is due.
            await self._client.async_authenticate()
            last_hour = await async_last_hour(self.hass, self._metadata["statistic_id"])
            first_day = recent_start
            if last_hour is not None:
                last_day = last_hour.astimezone(UTILITY_TIME_ZONE).date()
                oldest = today - timedelta(days=BACKFILL_DAYS)
                first_day = max(min(recent_start, last_day), oldest)
            latest = await self._async_sync_recent(today, first_day)
        except NovecAuthenticationError as err:
            self._login_rejections += 1
            if self._login_rejections >= LOGIN_REJECTIONS_BEFORE_REAUTH:
                raise ConfigEntryAuthFailed(str(err)) from err
            # Wait a full interval, so that a wrong password can't lock the account.
            raise UpdateFailed(str(err)) from err
        except NovecApiError as err:
            delay = min(FIRST_RETRY_DELAY * 2**self._failures, UPDATE_INTERVAL)
            self._failures = min(self._failures + 1, 10)
            raise UpdateFailed(str(err), retry_after=delay.total_seconds()) from err

        self._failures = 0
        self._login_rejections = 0
        await self._async_backfill(today, recent_start, restart=last_hour is None)
        if self._rate_schedule != RATE_SCHEDULE_NONE:
            await self._async_update_cost()
        return latest

    async def _async_update_cost(self) -> None:
        """Price the stored usage if it or the bills changed."""
        if self._bills is None:
            self._bills = [
                Bill.from_dict(bill)
                for bill in await self._bills_store.async_load() or []
            ]
        now = dt_util.utcnow()
        if self._bills_read is None or now - self._bills_read >= BILLS_INTERVAL:
            try:
                new = await self._client.async_fetch_bills(
                    now - timedelta(days=BACKFILL_DAYS)
                )
            except NovecApiError as err:
                _LOGGER.warning("Could not read NOVEC bills: %s", err)
            else:
                self._bills_read = now
                bills = merge_bills(self._bills, new)
                if bills != self._bills:
                    self._bills = bills
                    self._cost_outdated = True
                    await self._bills_store.async_save(
                        [bill.as_dict() for bill in bills]
                    )
        if self._cost_outdated:
            await async_store_cost(
                self.hass,
                self._metadata,
                self._cost_metadata,
                self._rate_schedule,
                self._bills,
            )
            self._cost_outdated = False

    async def _async_store_hours(self, hours: dict[datetime, HourUsage]) -> None:
        """Store usage and remember whether its cost has to be updated."""
        if await async_store_hours(self.hass, self._metadata, hours):
            self._cost_outdated = True

    async def _async_sync_recent(self, today: date, first_day: date) -> NovecUsageData:
        """Read the days since first_day."""
        intervals: list[UsageInterval] = []
        while first_day <= today:
            last_day = min(first_day + timedelta(days=WINDOW_DAYS - 1), today)
            intervals += await self._async_fetch(first_day, last_day)
            first_day = last_day + timedelta(days=1)
        if not intervals:
            raise NovecApiError("SmartHub returned no electric usage")

        await self._async_store_hours(hourly_usage(intervals))

        newest = max(intervals, key=lambda interval: interval.start)
        return NovecUsageData(
            latest_power_w=round(
                sum(
                    interval.average_power_w
                    for interval in intervals
                    if interval.start == newest.start
                ),
                1,
            ),
            latest_data=newest.start + newest.duration,
        )

    async def _async_backfill(
        self, today: date, recent_start: date, *, restart: bool
    ) -> None:
        """Read older usage once, newest first, until SmartHub has no more.

        Progress is kept after an error, and the next sync continues from there.
        """
        progress = None if restart else await self._backfill_store.async_load()
        if progress is None:
            progress = {"next_day": recent_start.isoformat(), "failures": 0}
        if progress["next_day"] is None:
            return

        # The last day that has not been read yet is the one before next_day.
        next_day: date | None = date.fromisoformat(progress["next_day"])
        oldest = today - timedelta(days=BACKFILL_DAYS)
        failures: int = progress["failures"]
        empty_windows = 0
        hours: dict[datetime, HourUsage] = {}
        try:
            while next_day is not None:
                last_day = next_day - timedelta(days=1)
                if last_day < oldest or empty_windows >= BACKFILL_EMPTY_WINDOWS:
                    next_day = None
                    break
                first_day = max(last_day - timedelta(days=WINDOW_DAYS - 1), oldest)
                intervals = await self._async_fetch(first_day, last_day)
                hours.update(hourly_usage(intervals))
                empty_windows = 0 if intervals else empty_windows + 1
                failures = 0
                next_day = first_day
                await asyncio.sleep(BACKFILL_PAUSE_SECONDS)
        except NovecApiError as err:
            failures += 1
            _LOGGER.warning("Could not read NOVEC usage before %s: %s", next_day, err)
            if failures >= BACKFILL_MAX_FAILURES:
                _LOGGER.warning("Giving up on older NOVEC usage")
                next_day = None

        await self._async_store_hours(hours)
        await self._backfill_store.async_save(
            {
                "next_day": next_day.isoformat() if next_day else None,
                "failures": failures,
            }
        )

    async def _async_fetch(
        self, first_day: date, last_day: date
    ) -> list[UsageInterval]:
        """Fetch usage, without placeholders for time that has not passed yet."""
        now = dt_util.utcnow()
        return [
            interval
            for interval in await self._client.async_fetch_usage(first_day, last_day)
            if interval.start + interval.duration <= now
        ]
