"""Sensors of the GL.iNet Fingerbot: battery, last press, its result, signal."""

from datetime import datetime

from homeassistant.components.sensor import (
    RestoreSensor,
    SensorDeviceClass,
    SensorEntity,
    SensorStateClass,
)
from homeassistant.const import PERCENTAGE, SIGNAL_STRENGTH_DECIBELS_MILLIWATT, EntityCategory
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback
from homeassistant.helpers.update_coordinator import CoordinatorEntity
from homeassistant.util import dt as dt_util

from . import (
    RESULT_FAILED,
    RESULT_IGNORED,
    RESULT_OK,
    RESULT_PARTIAL,
    Fingerbot,
    FingerbotConfigEntry,
)


async def async_setup_entry(
    hass: HomeAssistant,
    entry: FingerbotConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Add the sensors."""
    bot = entry.runtime_data
    async_add_entities(
        [
            FingerbotBattery(bot),
            FingerbotLastPress(bot),
            FingerbotLastResult(bot),
            FingerbotSignal(bot),
        ]
    )


class _FingerbotSensor(CoordinatorEntity[Fingerbot], SensorEntity):
    _attr_has_entity_name = True

    def __init__(self, bot: Fingerbot, key: str) -> None:
        super().__init__(bot)
        self._attr_unique_id = f"{bot.address}_{key}"
        self._attr_device_info = bot.device_info


class FingerbotBattery(_FingerbotSensor):
    """Read every 12 h and after each press."""

    _attr_device_class = SensorDeviceClass.BATTERY
    _attr_entity_category = EntityCategory.DIAGNOSTIC
    _attr_native_unit_of_measurement = PERCENTAGE
    _attr_state_class = SensorStateClass.MEASUREMENT

    def __init__(self, bot: Fingerbot) -> None:
        super().__init__(bot, "battery")

    @property
    def native_value(self) -> int | None:
        return self.coordinator.data


class _FingerbotPressSensor(_FingerbotSensor, RestoreSensor):
    """Known from the presses, not from the battery read: always available."""

    @property
    def available(self) -> bool:
        return True


class FingerbotLastPress(_FingerbotPressSensor):
    """Time of the last press the bot acknowledged; kept across restarts."""

    _attr_translation_key = "last_press"
    _attr_device_class = SensorDeviceClass.TIMESTAMP

    def __init__(self, bot: Fingerbot) -> None:
        super().__init__(bot, "last_press")

    async def async_added_to_hass(self) -> None:
        await super().async_added_to_hass()
        if self.coordinator.last_press is None and (
            last := await self.async_get_last_state()
        ):
            self.coordinator.last_press = dt_util.parse_datetime(last.state)

    @property
    def native_value(self) -> datetime | None:
        return self.coordinator.last_press


class FingerbotLastResult(_FingerbotPressSensor):
    """Result of the last press: ok, partial, failed, or ignored (one already running)."""

    _attr_translation_key = "last_result"
    _attr_device_class = SensorDeviceClass.ENUM
    _attr_options = [RESULT_OK, RESULT_PARTIAL, RESULT_FAILED, RESULT_IGNORED]

    def __init__(self, bot: Fingerbot) -> None:
        super().__init__(bot, "last_result")

    async def async_added_to_hass(self) -> None:
        await super().async_added_to_hass()
        if (
            self.coordinator.last_result is None
            and (last := await self.async_get_last_state())
            and last.state in self._attr_options
        ):
            self.coordinator.last_result = last.state

    @property
    def native_value(self) -> str | None:
        return self.coordinator.last_result


class FingerbotSignal(_FingerbotPressSensor):
    """Signal strength of the last advertisement (~every 10.7 s).

    Off by default: it changes with nearly every advertisement.
    """

    _attr_translation_key = "signal"
    _attr_device_class = SensorDeviceClass.SIGNAL_STRENGTH
    _attr_entity_category = EntityCategory.DIAGNOSTIC
    _attr_entity_registry_enabled_default = False
    _attr_native_unit_of_measurement = SIGNAL_STRENGTH_DECIBELS_MILLIWATT
    _attr_state_class = SensorStateClass.MEASUREMENT

    def __init__(self, bot: Fingerbot) -> None:
        super().__init__(bot, "signal")

    @property
    def native_value(self) -> int | None:
        return self.coordinator.rssi
