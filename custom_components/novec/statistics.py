"""Write NOVEC usage to Home Assistant's long-term statistics.

Each hour of usage is stored under the hour in which it happened. Reading the
same hour from SmartHub again replaces it, so repeated, late and corrected
readings never add up twice.
"""

from __future__ import annotations

from collections.abc import Iterable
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
from homeassistant.const import UnitOfEnergy
from homeassistant.core import HomeAssistant
from homeassistant.util import dt as dt_util
from homeassistant.util.unit_conversion import EnergyConverter

from .const import DOMAIN
from .parser import HOUR, UsageInterval

EPOCH = dt_util.utc_from_timestamp(0)
# Smaller differences are floating-point noise, not a corrected reading.
TOLERANCE_KWH = 0.00001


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
    location = re.sub(r"[^a-z0-9]+", "_", service_location.lower()).strip("_")
    return StatisticMetaData(
        mean_type=StatisticMeanType.NONE,
        has_sum=True,
        name=f"NOVEC electricity consumption ••••{account_number[-4:]}",
        source=DOMAIN,
        statistic_id=f"{DOMAIN}:electricity_consumption_{location}",
        unit_class=EnergyConverter.UNIT_CLASS,
        unit_of_measurement=UnitOfEnergy.KILO_WATT_HOUR,
    )


async def async_last_hour(hass: HomeAssistant, statistic_id: str) -> datetime | None:
    """Return the newest stored hour, or None if nothing is stored."""
    recorder = get_instance(hass)
    await recorder.async_block_till_done()
    last = await recorder.async_add_executor_job(
        get_last_statistics, hass, 1, statistic_id, False, {"sum"}
    )
    if not last.get(statistic_id):
        return None
    return dt_util.utc_from_timestamp(last[statistic_id][0]["start"])


async def async_store_hours(
    hass: HomeAssistant, metadata: StatisticMetaData, hours: dict[datetime, HourUsage]
) -> None:
    """Insert or replace hours and wait until they are saved.

    Statistics hold a running total, so a change to one hour also moves the
    total of every stored hour after it.
    """
    if not hours:
        return
    recorder = get_instance(hass)
    await recorder.async_block_till_done()
    statistic_id = metadata["statistic_id"]

    async def async_read(start: datetime, end: datetime | None) -> list[StatisticsRow]:
        rows = await recorder.async_add_executor_job(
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

    first = min(hours)
    before = await async_read(first - HOUR, first) or await async_read(EPOCH, first)
    total = (before[-1].get("sum") or 0.0) if before else 0.0
    stored = {
        dt_util.utc_from_timestamp(row["start"]): (
            row.get("state") or 0.0,
            row.get("sum") or 0.0,
        )
        for row in await async_read(first, None)
    }

    changed: list[StatisticData] = []
    for start in sorted(hours.keys() | stored.keys()):
        old = stored.get(start)
        new = hours.get(start)
        if new is None:
            assert old is not None
            energy = old[0]
        elif old is not None and not new.complete and new.energy_kwh < old[0]:
            # Part of an hour that was already stored in full.
            energy = old[0]
        else:
            energy = new.energy_kwh
        total += energy
        if (
            old is None
            or abs(old[0] - energy) > TOLERANCE_KWH
            or abs(old[1] - total) > TOLERANCE_KWH
        ):
            changed.append(
                StatisticData(start=start, state=round(energy, 6), sum=round(total, 6))
            )

    if changed:
        async_add_external_statistics(hass, metadata, changed)
        await recorder.async_block_till_done()
