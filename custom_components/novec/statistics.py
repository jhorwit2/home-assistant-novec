"""Write NOVEC usage to Home Assistant's long-term statistics.

Each hour of usage is stored under the hour in which it happened. Reading the
same hour from SmartHub again replaces it, so repeated, late and corrected
readings never add up twice.
"""

from __future__ import annotations

import asyncio
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from datetime import datetime, timedelta
import re

from homeassistant.components.recorder import get_instance
from homeassistant.components.recorder.models import (
    StatisticData,
    StatisticMeanType,
    StatisticMetaData,
)
from homeassistant.components.recorder.statistics import (
    StatisticsRow,
    async_add_external_statistics,
    get_last_statistics,
    statistics_during_period,
)
from homeassistant.components.recorder.tasks import SynchronizeTask
from homeassistant.const import UnitOfEnergy
from homeassistant.core import HomeAssistant
from homeassistant.util import dt as dt_util
from homeassistant.util.unit_conversion import EnergyConverter

from .billing import Bill, price_usage
from .const import DOMAIN
from .parser import HOUR, UsageInterval

EPOCH = dt_util.utc_from_timestamp(0)
# Smaller differences are floating-point noise, not a corrected reading.
TOLERANCE = 0.00001


@dataclass
class HourUsage:
    """Energy used in one hour and how much of the hour was reported."""

    energy_kwh: float = 0.0
    covered: timedelta = timedelta()

    @property
    def complete(self) -> bool:
        """Return whether SmartHub has reported the whole hour."""
        return self.covered >= HOUR


def hourly_usage(intervals: Iterable[UsageInterval]) -> dict[datetime, HourUsage]:
    """Add up intervals by the hour in which they started."""
    hours: dict[datetime, HourUsage] = {}
    for interval in intervals:
        start = interval.start.replace(minute=0, second=0, microsecond=0)
        hour = hours.setdefault(start, HourUsage())
        hour.energy_kwh += interval.energy_kwh
        hour.covered += interval.duration
    return hours


def consumption_metadata(
    account_number: str, service_location: str
) -> StatisticMetaData:
    """Describe the consumption statistic of one service location."""
    return StatisticMetaData(
        mean_type=StatisticMeanType.NONE,
        has_sum=True,
        name=f"NOVEC electricity consumption ••••{account_number[-4:]}",
        source=DOMAIN,
        statistic_id=f"{DOMAIN}:electricity_consumption_{_slug(service_location)}",
        unit_class=EnergyConverter.UNIT_CLASS,
        unit_of_measurement=UnitOfEnergy.KILO_WATT_HOUR,
    )


def cost_metadata(account_number: str, service_location: str) -> StatisticMetaData:
    """Describe the cost statistic of one service location."""
    return StatisticMetaData(
        mean_type=StatisticMeanType.NONE,
        has_sum=True,
        name=f"NOVEC electricity cost ••••{account_number[-4:]}",
        source=DOMAIN,
        statistic_id=f"{DOMAIN}:electricity_cost_{_slug(service_location)}",
        unit_class=None,
        unit_of_measurement="USD",
    )


def _slug(service_location: str) -> str:
    return re.sub(r"[^a-z0-9]+", "_", service_location.lower()).strip("_")


async def async_wait_for_recorder(hass: HomeAssistant) -> None:
    """Wait until the recorder has saved everything queued so far.

    Recorder.async_block_till_done is not enough. It returns at once when the
    queue is empty, even if the last import is still being written.
    """
    future: asyncio.Future[None] = hass.loop.create_future()
    get_instance(hass).queue_task(SynchronizeTask(future))
    await future


async def async_last_hour(hass: HomeAssistant, statistic_id: str) -> datetime | None:
    """Return the newest stored hour, or None if nothing is stored."""
    recorder = get_instance(hass)
    await async_wait_for_recorder(hass)
    last = await recorder.async_add_executor_job(
        get_last_statistics, hass, 1, statistic_id, False, {"sum"}
    )
    if not last.get(statistic_id):
        return None
    return dt_util.utc_from_timestamp(last[statistic_id][0]["start"])


async def async_store_hours(
    hass: HomeAssistant,
    metadata: StatisticMetaData,
    hours: Mapping[datetime, HourUsage],
) -> bool:
    """Insert or replace hours of usage and return whether anything changed."""
    return await _async_merge(
        hass,
        metadata,
        {start: (hour.energy_kwh, hour.complete) for start, hour in hours.items()},
    )


async def async_store_cost(
    hass: HomeAssistant,
    consumption: StatisticMetaData,
    cost: StatisticMetaData,
    schedule: str,
    bills: list[Bill],
) -> None:
    """Price all stored usage."""
    await async_wait_for_recorder(hass)
    usage = {
        dt_util.utc_from_timestamp(row["start"]): row.get("state") or 0.0
        for row in await _async_read(hass, consumption["statistic_id"], EPOCH, None)
    }
    costs = await hass.async_add_executor_job(price_usage, usage, schedule, bills)
    await _async_merge(
        hass, cost, {start: (amount, True) for start, amount in costs.items()}
    )


async def _async_read(
    hass: HomeAssistant, statistic_id: str, start: datetime, end: datetime | None
) -> list[StatisticsRow]:
    """Read the stored hours of a statistic."""
    rows = await get_instance(hass).async_add_executor_job(
        statistics_during_period,
        hass,
        start,
        end,
        {statistic_id},
        "hour",
        None,
        {"state", "sum"},
    )
    return rows.get(statistic_id, [])


async def _async_merge(
    hass: HomeAssistant,
    metadata: StatisticMetaData,
    hours: Mapping[datetime, tuple[float, bool]],
) -> bool:
    """Insert or replace hours, given as their value and whether it is complete.

    Returns whether anything changed.

    Statistics hold a running total, so a change to one hour also moves the
    total of every stored hour after it.
    """
    if not hours:
        return False
    await async_wait_for_recorder(hass)
    statistic_id = metadata["statistic_id"]

    first = min(hours)
    before = await _async_read(
        hass, statistic_id, first - HOUR, first
    ) or await _async_read(hass, statistic_id, EPOCH, first)
    total = (before[-1].get("sum") or 0.0) if before else 0.0
    stored = {
        dt_util.utc_from_timestamp(row["start"]): (
            row.get("state") or 0.0,
            row.get("sum") or 0.0,
        )
        for row in await _async_read(hass, statistic_id, first, None)
    }

    changed: list[StatisticData] = []
    for start in sorted(hours.keys() | stored.keys()):
        old = stored.get(start)
        if start not in hours:
            value = stored[start][0]
        else:
            value, complete = hours[start]
            if old is not None and not complete:
                # Part of an hour must not replace one that was stored in full.
                value = max(value, old[0])
        total += value
        if (
            old is None
            or abs(old[0] - value) > TOLERANCE
            or abs(old[1] - total) > TOLERANCE
        ):
            changed.append(
                StatisticData(start=start, state=round(value, 6), sum=round(total, 6))
            )

    if changed:
        async_add_external_statistics(hass, metadata, changed)
        await async_wait_for_recorder(hass)
    return bool(changed)
