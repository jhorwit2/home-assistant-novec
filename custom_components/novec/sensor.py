"""NOVEC SmartHub sensors."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime

from homeassistant.components.sensor import (
    SensorDeviceClass,
    SensorEntity,
    SensorEntityDescription,
    SensorStateClass,
)
from homeassistant.const import EntityCategory, UnitOfPower
from homeassistant.core import HomeAssistant
from homeassistant.helpers.device_registry import DeviceInfo
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from .const import DOMAIN
from .coordinator import NovecConfigEntry, NovecDataUpdateCoordinator, NovecUsageData


@dataclass(frozen=True, kw_only=True)
class NovecSensorDescription(SensorEntityDescription):
    """Describe a NOVEC sensor."""

    value: Callable[[NovecUsageData], float | datetime]


SENSORS = (
    NovecSensorDescription(
        key="latest_interval_power",
        name="Latest interval power",
        device_class=SensorDeviceClass.POWER,
        state_class=SensorStateClass.MEASUREMENT,
        native_unit_of_measurement=UnitOfPower.WATT,
        value=lambda data: data.latest_power_w,
    ),
    NovecSensorDescription(
        key="latest_data",
        name="Latest data",
        device_class=SensorDeviceClass.TIMESTAMP,
        entity_category=EntityCategory.DIAGNOSTIC,
        value=lambda data: data.latest_data,
    ),
)


async def async_setup_entry(
    hass: HomeAssistant,
    entry: NovecConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Set up NOVEC SmartHub sensors."""
    async_add_entities(
        NovecSensor(entry.runtime_data, entry, description) for description in SENSORS
    )


class NovecSensor(CoordinatorEntity[NovecDataUpdateCoordinator], SensorEntity):
    """A value from the newest NOVEC SmartHub interval."""

    _attr_has_entity_name = True
    entity_description: NovecSensorDescription

    def __init__(
        self,
        coordinator: NovecDataUpdateCoordinator,
        entry: NovecConfigEntry,
        description: NovecSensorDescription,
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

    @property
    def available(self) -> bool:
        """Keep the last known values when a sync fails.

        They describe a past interval and stay true. The latest data sensor
        shows how old they are.
        """
        return self.coordinator.data is not None

    @property
    def native_value(self) -> float | datetime | None:
        """Return the sensor's value."""
        if self.coordinator.data is None:
            return None
        return self.entity_description.value(self.coordinator.data)
