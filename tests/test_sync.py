"""Tests of the sync against a simulated portal and a real recorder."""

from __future__ import annotations

from datetime import UTC, date, datetime, timedelta

from freezegun.api import FrozenDateTimeFactory
import pytest
from pytest_homeassistant_custom_component.common import (
    MockConfigEntry,
    async_fire_time_changed,
)

from custom_components.novec.const import DOMAIN
from custom_components.novec.rates import hourly_cost
from custom_components.novec.statistics import async_wait_for_recorder
from homeassistant.components.recorder import Recorder, get_instance
from homeassistant.components.recorder.statistics import statistics_during_period
from homeassistant.config_entries import ConfigEntryState
from homeassistant.core import HomeAssistant
from homeassistant.helpers import entity_registry as er
from homeassistant.util import dt as dt_util

from .conftest import LOCATION, NOW, PASSWORD, FakePortal, make_bill

STATISTIC_ID = f"{DOMAIN}:electricity_consumption_{LOCATION}"
COST_ID = f"{DOMAIN}:electricity_cost_{LOCATION}"
POWER = "sensor.novec_electricity_latest_interval_power"
LATEST_DATA = "sensor.novec_electricity_latest_data"


@pytest.fixture(autouse=True)
def prepare(
    recorder_mock: Recorder,
    enable_custom_integrations: None,
    freezer: FrozenDateTimeFactory,
) -> None:
    freezer.move_to(NOW)


async def setup(hass: HomeAssistant, entry: MockConfigEntry) -> None:
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done(wait_background_tasks=True)


async def advance(
    hass: HomeAssistant, freezer: FrozenDateTimeFactory, delta: timedelta
) -> None:
    freezer.tick(delta)
    async_fire_time_changed(hass)
    await hass.async_block_till_done(wait_background_tasks=True)


async def hours(
    hass: HomeAssistant, statistic_id: str = STATISTIC_ID
) -> dict[datetime, float]:
    """Return the change in each hour as the Energy dashboard computes it."""
    await async_wait_for_recorder(hass)
    rows = await get_instance(hass).async_add_executor_job(
        statistics_during_period,
        hass,
        datetime(2020, 1, 1, tzinfo=UTC),
        None,
        {statistic_id},
        "hour",
        None,
        {"change"},
    )
    return {
        dt_util.utc_from_timestamp(row["start"]): round(row["change"], 4)
        for row in rows.get(statistic_id, [])
    }


def expected(first: datetime, until: datetime) -> dict[datetime, float]:
    """Return 1 kWh for each hour between two local times in summer."""
    offset = timedelta(hours=4)
    count = int((until - first) / timedelta(hours=1))
    return {
        (first + offset + timedelta(hours=n)).replace(tzinfo=UTC): 1.0
        for n in range(count)
    }


async def test_first_sync_reads_all_history(
    hass: HomeAssistant, portal: FakePortal, entry: MockConfigEntry
) -> None:
    portal.pending = 2
    await setup(hass, entry)
    assert await hours(hass) == expected(portal.first_data, portal.data_until)
    assert hass.states.get(POWER).state == "1000.0"
    assert hass.states.get(LATEST_DATA).state == "2026-09-11T03:00:00+00:00"


async def test_keeps_syncing_after_the_session_ends(
    hass: HomeAssistant,
    portal: FakePortal,
    entry: MockConfigEntry,
    freezer: FrozenDateTimeFactory,
) -> None:
    await setup(hass, entry)
    for _ in range(48):
        portal.expire_session()
        portal.data_until += timedelta(hours=1)
        await advance(hass, freezer, timedelta(hours=1, seconds=1))
    assert await hours(hass) == expected(portal.first_data, portal.data_until)
    assert entry.runtime_data.last_update_success


async def test_session_ending_during_a_sync(
    hass: HomeAssistant, portal: FakePortal, entry: MockConfigEntry
) -> None:
    original = portal._authorized
    requests = 0

    def expire_sometimes(request) -> bool:
        nonlocal requests
        requests += 1
        if requests % 2:
            portal.expire_session()
        return original(request)

    portal._authorized = expire_sometimes
    await setup(hass, entry)
    assert await hours(hass) == expected(portal.first_data, portal.data_until)


async def test_restarts_and_repeated_syncs_never_count_twice(
    hass: HomeAssistant,
    portal: FakePortal,
    entry: MockConfigEntry,
    freezer: FrozenDateTimeFactory,
) -> None:
    await setup(hass, entry)
    before = await hours(hass)
    for _ in range(3):
        assert await hass.config_entries.async_reload(entry.entry_id)
        await hass.async_block_till_done(wait_background_tasks=True)
        await advance(hass, freezer, timedelta(hours=1, seconds=1))
    assert await hours(hass) == before


async def test_corrected_and_partial_hours(
    hass: HomeAssistant,
    portal: FakePortal,
    entry: MockConfigEntry,
    freezer: FrozenDateTimeFactory,
) -> None:
    portal.data_until = datetime(2026, 9, 10, 22, 30)
    await setup(hass, entry)
    last = datetime(2026, 9, 11, 2, tzinfo=UTC)
    assert (await hours(hass))[last] == 0.5

    portal.data_until = datetime(2026, 9, 10, 23, 0)
    portal.overrides[datetime(2026, 9, 5, 12, 0)] = 2.25
    await advance(hass, freezer, timedelta(hours=1, seconds=1))
    want = expected(portal.first_data, portal.data_until)
    want[datetime(2026, 9, 5, 16, tzinfo=UTC)] = 3.0
    assert await hours(hass) == want

    # Less data than before must not erase what is stored.
    portal.data_until = datetime(2026, 9, 10, 22, 30)
    await advance(hass, freezer, timedelta(hours=1, seconds=1))
    assert await hours(hass) == want


async def test_fills_the_gap_after_a_long_outage(
    hass: HomeAssistant,
    portal: FakePortal,
    entry: MockConfigEntry,
    freezer: FrozenDateTimeFactory,
) -> None:
    await setup(hass, entry)
    assert await hass.config_entries.async_unload(entry.entry_id)
    freezer.tick(timedelta(days=35))
    portal.data_until += timedelta(days=35)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done(wait_background_tasks=True)
    assert await hours(hass) == expected(portal.first_data, portal.data_until)


async def test_portal_outage_recovers_without_a_restart(
    hass: HomeAssistant,
    portal: FakePortal,
    entry: MockConfigEntry,
    freezer: FrozenDateTimeFactory,
) -> None:
    portal.login_status = 503
    await setup(hass, entry)
    assert entry.state is ConfigEntryState.LOADED
    assert hass.states.get(POWER).state == "unavailable"
    for _ in range(10):
        await advance(hass, freezer, timedelta(hours=1, seconds=1))
    assert not hass.config_entries.flow.async_progress()

    portal.login_status = 200
    await advance(hass, freezer, timedelta(hours=1, seconds=1))
    assert await hours(hass) == expected(portal.first_data, portal.data_until)

    # A failed sync keeps the last values, and the first retry is quick.
    portal.poll_status = 500
    await advance(hass, freezer, timedelta(hours=1, seconds=1))
    assert not entry.runtime_data.last_update_success
    assert hass.states.get(POWER).state == "1000.0"
    portal.poll_status = 200
    await advance(hass, freezer, timedelta(minutes=5, seconds=1))
    assert entry.runtime_data.last_update_success


async def test_interrupted_backfill_continues(
    hass: HomeAssistant,
    portal: FakePortal,
    entry: MockConfigEntry,
    freezer: FrozenDateTimeFactory,
) -> None:
    original = portal._authorized

    def fail_old_windows(request) -> bool:
        if len(portal.polls) >= 1:
            portal.poll_status = 500
        return original(request)

    portal._authorized = fail_old_windows
    await setup(hass, entry)
    assert min(await hours(hass)) == datetime(2026, 9, 2, 4, tzinfo=UTC)

    portal._authorized = original
    portal.poll_status = 200
    await advance(hass, freezer, timedelta(hours=1, seconds=1))
    assert await hours(hass) == expected(portal.first_data, portal.data_until)

    assert await hours(hass, COST_ID) == priced(await hours(hass), "r_1")

    # Once history is complete, a sync reads only the recent days.
    portal.polls.clear()
    await advance(hass, freezer, timedelta(hours=1, seconds=1))
    assert len(portal.polls) == 1


async def test_one_rejected_login_is_not_a_bad_password(
    hass: HomeAssistant,
    portal: FakePortal,
    entry: MockConfigEntry,
    freezer: FrozenDateTimeFactory,
) -> None:
    await setup(hass, entry)
    portal.login_status = 401
    await advance(hass, freezer, timedelta(hours=1, seconds=1))
    portal.login_status = 200
    await advance(hass, freezer, timedelta(hours=1, seconds=1))
    assert entry.runtime_data.last_update_success
    assert not hass.config_entries.flow.async_progress()


async def test_changed_password_asks_for_a_new_one(
    hass: HomeAssistant,
    portal: FakePortal,
    entry: MockConfigEntry,
    freezer: FrozenDateTimeFactory,
) -> None:
    await setup(hass, entry)
    portal.password = "new"
    for _ in range(3):
        await advance(hass, freezer, timedelta(hours=1, seconds=1))
    [flow] = hass.config_entries.flow.async_progress()
    assert flow["step_id"] == "reauth_confirm"
    logins = portal.logins
    await advance(hass, freezer, timedelta(hours=5))
    assert portal.logins == logins

    login = {"username": entry.data["username"], "password": PASSWORD}
    result = await hass.config_entries.flow.async_configure(flow["flow_id"], login)
    assert result["errors"] == {"base": "invalid_auth"}
    login["password"] = "new"
    result = await hass.config_entries.flow.async_configure(flow["flow_id"], login)
    assert result["reason"] == "reauth_successful"
    await hass.async_block_till_done(wait_background_tasks=True)
    assert entry.data["password"] == "new"
    assert entry.runtime_data.last_update_success


async def test_add_integration(hass: HomeAssistant, portal: FakePortal) -> None:
    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": "user"}
    )
    login = {"username": "user@example.com", "password": PASSWORD}
    result = await hass.config_entries.flow.async_configure(result["flow_id"], login)
    assert result["type"] == "create_entry"
    await hass.async_block_till_done(wait_background_tasks=True)
    assert await hours(hass) == expected(portal.first_data, portal.data_until)


async def test_upgrade_replaces_the_old_total(
    hass: HomeAssistant, portal: FakePortal, entry: MockConfigEntry, hass_storage
) -> None:
    old = MockConfigEntry(
        domain=DOMAIN,
        version=1,
        minor_version=1,
        unique_id=entry.unique_id,
        data=entry.data,
    )
    old.add_to_hass(hass)
    hass_storage[f"{DOMAIN}.{old.entry_id}"] = {
        "version": 1,
        "key": f"{DOMAIN}.{old.entry_id}",
        "data": {"total_kwh": 5066.55, "seen_intervals": {}},
    }
    registry = er.async_get(hass)
    consumption, power = (
        registry.async_get_or_create(
            "sensor",
            DOMAIN,
            f"{old.entry_id}_{key}",
            config_entry=old,
            suggested_object_id=f"novec_electricity_{name}",
        ).entity_id
        for key, name in (
            ("electricity_consumption", "electricity_consumption"),
            ("latest_interval_power", "latest_interval_power"),
        )
    )
    assert await hass.config_entries.async_setup(old.entry_id)
    await hass.async_block_till_done(wait_background_tasks=True)
    assert old.minor_version == 2
    assert registry.async_get(consumption) is None
    assert hass.states.get(power).state == "1000.0"
    assert f"{DOMAIN}.{old.entry_id}" not in hass_storage
    assert await hours(hass) == expected(portal.first_data, portal.data_until)


def priced(usage: dict[datetime, float], schedule: str) -> dict[datetime, float]:
    """Return what the usage should cost."""
    return {
        start: pytest.approx(hourly_cost(schedule, start, kwh), abs=0.0002)
        for start, kwh in usage.items()
    }


async def test_cost_follows_usage(
    hass: HomeAssistant,
    portal: FakePortal,
    entry: MockConfigEntry,
    freezer: FrozenDateTimeFactory,
) -> None:
    await setup(hass, entry)
    usage = await hours(hass)
    assert await hours(hass, COST_ID) == priced(usage, "r_1")

    # A late correction changes the cost of its hour and nothing else.
    portal.overrides[datetime(2026, 9, 5, 12, 0)] = 2.25
    portal.data_until += timedelta(hours=1)
    await advance(hass, freezer, timedelta(hours=1, seconds=1))
    corrected = await hours(hass)
    assert corrected != usage
    assert await hours(hass, COST_ID) == priced(corrected, "r_1")


async def test_changing_the_rate_schedule(
    hass: HomeAssistant, portal: FakePortal, entry: MockConfigEntry
) -> None:
    await setup(hass, entry)
    for schedule in ("r_1_ev", "r_1"):
        flow = await hass.config_entries.options.async_init(entry.entry_id)
        await hass.config_entries.options.async_configure(
            flow["flow_id"], {"rate_schedule": schedule}
        )
        await hass.async_block_till_done(wait_background_tasks=True)
        assert await hours(hass, COST_ID) == priced(await hours(hass), schedule)


async def test_cost_can_be_turned_off(
    hass: HomeAssistant, portal: FakePortal, entry: MockConfigEntry
) -> None:
    entry.add_to_hass(hass)
    hass.config_entries.async_update_entry(entry, options={"rate_schedule": "none"})
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done(wait_background_tasks=True)
    assert await hours(hass)
    assert await hours(hass, COST_ID) == {}


def between(
    values: dict[datetime, float], first_day: datetime, end_day: datetime
) -> float:
    """Add up the hours between two local midnights in summer."""
    offset = timedelta(hours=4)
    return sum(
        value
        for start, value in values.items()
        if first_day + offset <= start.replace(tzinfo=None) < end_day + offset
    )


async def test_cost_matches_a_bill_once_it_is_posted(
    hass: HomeAssistant,
    portal: FakePortal,
    entry: MockConfigEntry,
    freezer: FrozenDateTimeFactory,
) -> None:
    await setup(hass, entry)
    begin, end = datetime(2026, 8, 21), datetime(2026, 9, 5)
    estimate = await hours(hass, COST_ID)

    portal.bills = [make_bill(begin.date(), end.date(), 360, 61.0)]
    for _ in range(6):
        await advance(hass, freezer, timedelta(hours=1, seconds=1))
    cost = await hours(hass, COST_ID)
    assert between(cost, begin, end) == pytest.approx(61.0, abs=0.01)
    # Later usage stays an estimate, adjusted by how the bill compared.
    factor = 61.0 / between(estimate, begin, end)
    assert between(cost, end, datetime(2026, 9, 11)) == pytest.approx(
        between(estimate, end, datetime(2026, 9, 11)) * factor, abs=0.02
    )

    # The bill still applies after a restart while SmartHub can't show it.
    portal.bills_status = 500
    assert await hass.config_entries.async_reload(entry.entry_id)
    await hass.async_block_till_done(wait_background_tasks=True)
    assert await hours(hass, COST_ID) == cost
    assert entry.runtime_data.last_update_success


async def test_unreadable_bills_do_not_stop_the_sync(
    hass: HomeAssistant, portal: FakePortal, entry: MockConfigEntry
) -> None:
    bill = make_bill(date(2026, 8, 21), date(2026, 9, 5), 360, 61.0)
    del bill["serviceLocations"][0]["readings"][0]["presentReadDate"]
    portal.bills = [bill]
    await setup(hass, entry)
    assert entry.runtime_data.last_update_success
    assert await hours(hass, COST_ID) == priced(await hours(hass), "r_1")
