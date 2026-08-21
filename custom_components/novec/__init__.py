"""Set up the NOVEC SmartHub integration."""

from __future__ import annotations

from homeassistant.config_entries import ConfigEntry
from homeassistant.const import CONF_PASSWORD, CONF_USERNAME
from homeassistant.core import HomeAssistant
from homeassistant.helpers.aiohttp_client import async_get_clientsession

from .api import NovecApiClient
from .const import CONF_ACCOUNT_NUMBER, CONF_SERVICE_LOCATION, DOMAIN, PLATFORMS
from .coordinator import NovecDataUpdateCoordinator

NovecConfigEntry = ConfigEntry


async def async_setup_entry(hass: HomeAssistant, entry: NovecConfigEntry) -> bool:
    """Set up NOVEC SmartHub from a config entry."""
    client = NovecApiClient(
        session=async_get_clientsession(hass),
        username=entry.data[CONF_USERNAME],
        password=entry.data[CONF_PASSWORD],
        account_number=entry.data[CONF_ACCOUNT_NUMBER],
        service_location=entry.data[CONF_SERVICE_LOCATION],
    )
    coordinator = NovecDataUpdateCoordinator(hass, entry, client)

    await coordinator.async_load_cache()
    await coordinator.async_config_entry_first_refresh()

    entry.runtime_data = coordinator
    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    entry.async_on_unload(entry.add_update_listener(_async_update_listener))
    return True


async def _async_update_listener(hass: HomeAssistant, entry: NovecConfigEntry) -> None:
    """Reload the integration after its settings change."""
    await hass.config_entries.async_reload(entry.entry_id)


async def async_unload_entry(hass: HomeAssistant, entry: NovecConfigEntry) -> bool:
    """Unload a NOVEC SmartHub config entry."""
    return await hass.config_entries.async_unload_platforms(entry, PLATFORMS)
