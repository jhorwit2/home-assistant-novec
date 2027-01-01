"""Set up the NOVEC SmartHub integration."""

from __future__ import annotations

from homeassistant.const import Platform
from homeassistant.core import HomeAssistant
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.storage import Store

from .const import DOMAIN
from .coordinator import (
    NovecConfigEntry,
    NovecDataUpdateCoordinator,
    backfill_store,
    bills_store,
)

PLATFORMS = [Platform.SENSOR]


async def async_setup_entry(hass: HomeAssistant, entry: NovecConfigEntry) -> bool:
    """Set up NOVEC SmartHub from a config entry."""
    coordinator = NovecDataUpdateCoordinator(hass, entry)
    entry.runtime_data = coordinator
    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    # The first sync reads up to two years of usage, and SmartHub may be down.
    # Neither should hold up Home Assistant; the coordinator retries by itself.
    entry.async_create_background_task(
        hass, coordinator.async_refresh(), f"{DOMAIN} first sync"
    )
    return True


async def async_unload_entry(hass: HomeAssistant, entry: NovecConfigEntry) -> bool:
    """Unload a NOVEC SmartHub config entry."""
    return await hass.config_entries.async_unload_platforms(entry, PLATFORMS)


async def async_remove_entry(hass: HomeAssistant, entry: NovecConfigEntry) -> None:
    """Forget what the entry stored, but keep the recorded statistics."""
    await backfill_store(hass, entry.entry_id).async_remove()
    await bills_store(hass, entry.entry_id).async_remove()


async def async_migrate_entry(hass: HomeAssistant, entry: NovecConfigEntry) -> bool:
    """Migrate an entry from an older release."""
    if entry.version > 1:
        return False
    if entry.minor_version < 2:
        # The cumulative sensor counted usage twice. Statistics replace it.
        registry = er.async_get(hass)
        entity_id = registry.async_get_entity_id(
            "sensor", DOMAIN, f"{entry.entry_id}_electricity_consumption"
        )
        if entity_id:
            registry.async_remove(entity_id)
        await Store(hass, 1, f"{DOMAIN}.{entry.entry_id}").async_remove()
        hass.config_entries.async_update_entry(entry, minor_version=2)
    return True
