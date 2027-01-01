"""NOVEC's published residential rates.

Sources: the R-1 and R-1-EV schedules on https://www.novec.com (About NOVEC,
Regulated Rates) and the notices on the PCA page. Add a RatePeriod to both
schedules whenever NOVEC changes a rate. Taxes are not included. Posted bills
correct for both, see billing.py.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime, time
from typing import Final

from .const import UTILITY_TIME_ZONE
from .parser import HOUR

ON_PEAK_HOURS: Final = range(6, 23)


@dataclass(frozen=True)
class RatePeriod:
    """Rates from one effective date until the next one."""

    effective: date
    service_charge: float  # $ per month
    delivery: float  # $ per kWh, as are all rates below
    supply_on_peak: float
    supply_off_peak: float
    power_cost_adjustment: float


# The power cost adjustment before 2026 is not known, so older usage has a cost
# only where there is a bill.
SCHEDULES: Final[dict[str, tuple[RatePeriod, ...]]] = {
    "r_1": (
        RatePeriod(date(2026, 1, 1), 21.30, 0.01348, 0.09731, 0.09731, 0.01320),
        RatePeriod(date(2026, 11, 1), 22.36, 0.01415, 0.09731, 0.09731, 0.02482),
    ),
    "r_1_ev": (
        RatePeriod(date(2026, 1, 1), 17.33, 0.01689, 0.11005, 0.05631, 0.01320),
        RatePeriod(date(2026, 11, 1), 18.19, 0.01773, 0.11005, 0.05631, 0.02482),
    ),
}


def hourly_cost(
    schedule: str, start: datetime, energy_kwh: float, rates_on: date | None = None
) -> float | None:
    """Return the cost of one hour, or None if its rates are not known.

    Uses the rates of another day if rates_on is given. The monthly service
    charge is spread evenly over the hours of the month.
    """
    local = start.astimezone(UTILITY_TIME_ZONE)
    rates_on = rates_on or local.date()
    period = None
    for candidate in SCHEDULES[schedule]:
        if candidate.effective <= rates_on:
            period = candidate
    if period is None:
        return None
    supply = (
        period.supply_on_peak if local.hour in ON_PEAK_HOURS else period.supply_off_peak
    )
    rate = period.delivery + supply + period.power_cost_adjustment
    return energy_kwh * rate + period.service_charge / _hours_in_month(local)


def _hours_in_month(local: datetime) -> float:
    """Return the length of a local month, which clock changes alter."""
    first = date(local.year, local.month, 1)
    following = date(local.year + local.month // 12, local.month % 12 + 1, 1)
    # Compare timestamps: subtracting local times ignores clock changes.
    start, end = (
        datetime.combine(day, time(), UTILITY_TIME_ZONE).timestamp()
        for day in (first, following)
    )
    return (end - start) / HOUR.total_seconds()
