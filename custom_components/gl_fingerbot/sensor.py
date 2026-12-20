"""Battery sensor of the GL.iNet Fingerbot."""

from homeassistant.components.sensor import (
    SensorDeviceClass,
    SensorEntity,
    SensorStateClass,
)
from homeassistant.const import PERCENTAGE, EntityCategory
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from . import Fingerbot, FingerbotConfigEntry


async def async_setup_entry(
    hass: HomeAssistant,
    entry: FingerbotConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Add the battery sensor."""
    async_add_entities([FingerbotBattery(entry.runtime_data)])


class FingerbotBattery(CoordinatorEntity[Fingerbot], SensorEntity):
    """Read every 12 h and after each press."""

    _attr_has_entity_name = True
    _attr_device_class = SensorDeviceClass.BATTERY
    _attr_entity_category = EntityCategory.DIAGNOSTIC
    _attr_native_unit_of_measurement = PERCENTAGE
    _attr_state_class = SensorStateClass.MEASUREMENT

    def __init__(self, bot: Fingerbot) -> None:
        super().__init__(bot)
        self._attr_unique_id = f"{bot.address}_battery"
        self._attr_device_info = bot.device_info

    @property
    def native_value(self) -> int | None:
        return self.coordinator.data
