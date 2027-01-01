"""Price hourly usage so that it adds up to the posted bills."""

from __future__ import annotations

from bisect import bisect_left
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta
import logging
from typing import Any

from .const import UTILITY_TIME_ZONE
from .parser import HOUR, NovecApiError
from .rates import hourly_cost

_LOGGER = logging.getLogger(__name__)

# Entries about paying a bill, which SmartHub lists among its charges.
LEDGER_CHARGES = {"PAYMENT", "TRANSACTION_INQUIRY_FOR_A_BILLING"}
# SmartHub leaves out an hour when clocks go back.
ALLOWED_MISSING_HOURS = 2
# A bill this far from the published rates is misread or a special case.
PLAUSIBLE_FACTORS = (0.5, 2.0)
ESTIMATE_BILLS = 3
# The current period is open for about a month, and a while longer until its bill.
LONGEST_PERIOD = timedelta(days=50)


@dataclass(frozen=True)
class Bill:
    """What a posted bill says about one service location.

    The bill covers the time from midnight on read_from to midnight on read_to.
    """

    read_from: date
    read_to: date
    energy_kwh: float
    amount: float

    def as_dict(self) -> dict[str, Any]:
        """Return the bill in a form that can be stored as JSON."""
        return {
            "read_from": self.read_from.isoformat(),
            "read_to": self.read_to.isoformat(),
            "energy_kwh": self.energy_kwh,
            "amount": self.amount,
        }

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> Bill:
        """Restore a stored bill."""
        return cls(
            date.fromisoformat(data["read_from"]),
            date.fromisoformat(data["read_to"]),
            data["energy_kwh"],
            data["amount"],
        )


def parse_bills_response(payload: Any, service_location: str) -> list[Bill]:
    """Return the bills of one service location, oldest first.

    The amount is everything charged for the location: energy, service charge,
    taxes and extras such as the Operation Round Up donation.
    """
    if not isinstance(payload, list):
        raise NovecApiError("unexpected billing history response")
    posted: list[tuple[float, Bill]] = []
    try:
        for account in payload:
            for overview in account.get("billOverviews") or []:
                bill = _parse_bill(overview, service_location)
                if bill is not None:
                    posted.append((overview.get("billingDate") or 0, bill))
    except (AttributeError, KeyError, TypeError, ValueError) as err:
        raise NovecApiError("unexpected billing history response") from err
    # A later bill for the same period corrects the earlier one.
    posted.sort(key=lambda item: item[0])
    return merge_bills([], [bill for _, bill in posted])


def merge_bills(known: Iterable[Bill], new: Iterable[Bill]) -> list[Bill]:
    """Add new bills to known ones, replacing those for the same period."""
    bills = {bill.read_from: bill for bill in (*known, *new)}
    return [bills[key] for key in sorted(bills)]


def _parse_bill(overview: dict[str, Any], service_location: str) -> Bill | None:
    """Return the location's part of a bill, or None if it has none."""
    readings = [
        reading
        for location in overview.get("serviceLocations") or []
        if str(location.get("serviceLocation")) == service_location
        for reading in location.get("readings") or []
    ]
    if not readings:
        return None
    read_from = min(_local_date(reading["previousReadDate"]) for reading in readings)
    read_to = max(_local_date(reading["presentReadDate"]) for reading in readings)
    amount = sum(
        float(charge["chargeAmount"])
        for charge in overview.get("charges") or []
        if charge.get("chargeType") not in LEDGER_CHARGES
        # Some charges belong to the whole bill and name no location.
        and str(charge.get("serviceLocation") or "").strip() in ("", service_location)
    )
    if read_from >= read_to or amount <= 0:
        return None
    total = overview.get("originalBillAmount")
    if isinstance(total, int | float) and abs(total - amount) >= 0.01:
        _LOGGER.warning(
            "The charges of the NOVEC bill to %s add up to $%.2f, not $%.2f",
            read_to,
            amount,
            total,
        )
    return Bill(
        read_from,
        read_to,
        sum(float(reading.get("usage") or 0) for reading in readings),
        round(amount, 2),
    )


def _local_date(milliseconds: float) -> date:
    return datetime.fromtimestamp(milliseconds / 1000, UTILITY_TIME_ZONE).date()


def price_usage(
    usage: Mapping[datetime, float], schedule: str, bills: Sequence[Bill]
) -> dict[datetime, float]:
    """Return the cost of each hour of usage.

    The published rates decide how a bill is divided over its hours. Hours that
    are not billed yet are estimated from those rates and how the latest bills
    compared with them, which accounts for taxes.

    NOVEC bills a whole period at the rates of its last day, even if they
    changed during the period.
    """
    starts = sorted(usage)
    billed: dict[datetime, float] = {}
    compared: list[tuple[float, float]] = []

    for bill in bills:
        begin, end = _midnight(bill.read_from), _midnight(bill.read_to)
        hours = starts[bisect_left(starts, begin) : bisect_left(starts, end)]
        energy = sum(usage[start] for start in hours)
        if energy <= 0:
            continue
        amount = bill.amount
        expected_hours = (end.timestamp() - begin.timestamp()) / HOUR.total_seconds()
        if expected_hours - len(hours) > ALLOWED_MISSING_HOURS:
            # Only part of this period is stored, so it gets part of the bill.
            if bill.energy_kwh <= 0:
                continue
            amount *= min(1.0, energy / bill.energy_kwh)

        rated = _published(usage, hours, schedule, bill.read_to)
        if rated:
            weights, total = rated, sum(rated.values())
            factor = amount / total
            if not PLAUSIBLE_FACTORS[0] <= factor <= PLAUSIBLE_FACTORS[1]:
                _LOGGER.warning(
                    "Ignoring the NOVEC bill from %s to %s: $%.2f is too far from"
                    " the $%.2f expected for the recorded usage",
                    bill.read_from,
                    bill.read_to,
                    amount,
                    total,
                )
                continue
            compared.append((amount, total))
        else:
            # The rates of that time are not known.
            weights, total = {start: usage[start] for start in hours}, energy
        for start in hours:
            billed[start] = weights[start] * amount / total

    recent = compared[-ESTIMATE_BILLS:]
    factor = (
        sum(amount for amount, _ in recent) / sum(total for _, total in recent)
        if recent
        else 1.0
    )
    published = _published(usage, starts, schedule)
    if bills and starts:
        open_hours = starts[bisect_left(starts, _midnight(bills[-1].read_to)) :]
        if open_hours and open_hours[-1] - open_hours[0] < LONGEST_PERIOD:
            last_day = open_hours[-1].astimezone(UTILITY_TIME_ZONE).date()
            published |= _published(usage, open_hours, schedule, last_day)
    estimated = {start: cost * factor for start, cost in published.items()}
    return dict(sorted((estimated | billed).items()))


def _published(
    usage: Mapping[datetime, float],
    hours: Iterable[datetime],
    schedule: str,
    rates_on: date | None = None,
) -> dict[datetime, float]:
    """Return the cost at published rates of the hours whose rates are known."""
    return {
        start: cost
        for start in hours
        if (cost := hourly_cost(schedule, start, usage[start], rates_on)) is not None
    }


def _midnight(day: date) -> datetime:
    return datetime.combine(day, time(), UTILITY_TIME_ZONE)
