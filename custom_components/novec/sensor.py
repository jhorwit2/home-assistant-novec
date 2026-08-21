"""NOVEC SmartHub sensors."""

from __future__ import annotations

from homeassistant.components.sensor import (
    SensorDeviceClass,
    SensorEntity,
    SensorEntityDescription,
    SensorStateClass,
)
from homeassistant.config_entries import ConfigEntry
from homeassistant.const import UnitOfEnergy, UnitOfPower
from homeassistant.core import HomeAssistant
from homeassistant.helpers.device_registry import DeviceInfo
from homeassistant.helpers.entity_platform import AddEntitiesCallback
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from .const import DOMAIN
from .coordinator import NovecDataUpdateCoordinator

ENERGY_DESCRIPTION = SensorEntityDescription(
    key="electricity_consumption",
    name="Electricity consumption",
    device_class=SensorDeviceClass.ENERGY,
    state_class=SensorStateClass.TOTAL_INCREASING,
    native_unit_of_measurement=UnitOfEnergy.KILO_WATT_HOUR,
)
POWER_DESCRIPTION = SensorEntityDescription(
    key="latest_interval_power",
    name="Latest interval power",
    device_class=SensorDeviceClass.POWER,
    state_class=SensorStateClass.MEASUREMENT,
    native_unit_of_measurement=UnitOfPower.WATT,
)


async def async_setup_entry(
    hass: HomeAssistant,
    entry: ConfigEntry[NovecDataUpdateCoordinator],
    async_add_entities: AddEntitiesCallback,
) -> None:
    """Set up NOVEC SmartHub sensors."""
    async_add_entities(
        [
            NovecEnergySensor(entry.runtime_data, entry, ENERGY_DESCRIPTION),
            NovecPowerSensor(entry.runtime_data, entry, POWER_DESCRIPTION),
        ]
    )


class NovecSensor(CoordinatorEntity[NovecDataUpdateCoordinator], SensorEntity):
    """Base class for NOVEC SmartHub sensors."""

    _attr_has_entity_name = True
    _attr_suggested_display_precision = 3

    def __init__(
        self,
        coordinator: NovecDataUpdateCoordinator,
        entry: ConfigEntry,
        description: SensorEntityDescription,
    ) -> None:
        """Initialize a NOVEC sensor."""
        super().__init__(coordinator)
        self.entity_description = description
        self._attr_unique_id = f"{entry.entry_id}_{description.key}"
        self._attr_device_info = DeviceInfo(
            identifiers={(DOMAIN, entry.entry_id)},
            manufacturer="NOVEC",
            model="SmartHub",
            name="NOVEC electricity",
        )


class NovecEnergySensor(NovecSensor):
    """Cumulative NOVEC electricity consumption in kWh."""

    @property
    def native_value(self) -> float:
        """Return total imported energy."""
        return self.coordinator.data.total_kwh


class NovecPowerSensor(NovecSensor):
    """Average power for the latest SmartHub interval."""

    @property
    def native_value(self) -> float | None:
        """Return the latest interval's average power in watts."""
        interval = self.coordinator.data.latest_interval
        if interval is None:
            return None
        return round(interval.average_power_w, 1)
