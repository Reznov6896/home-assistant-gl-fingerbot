"""Hold switch of the GL.iNet Fingerbot: press and stay down until turned off."""

from typing import Any

from homeassistant.components.switch import SwitchEntity
from homeassistant.const import STATE_ON
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback
from homeassistant.helpers.restore_state import RestoreEntity
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from . import CMD_HOLD, CMD_RELEASE, Fingerbot, FingerbotConfigEntry


async def async_setup_entry(
    hass: HomeAssistant,
    entry: FingerbotConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Add the hold switch."""
    async_add_entities([FingerbotHoldSwitch(entry.runtime_data)])


class FingerbotHoldSwitch(CoordinatorEntity[Fingerbot], SwitchEntity, RestoreEntity):
    """The bot can't report whether it is down, so the state is assumed.

    It goes down to the angle the bot kept, i.e. the one of the last press.
    Press and Bring the finger back turn it off too.
    """

    _attr_has_entity_name = True
    _attr_translation_key = "hold"
    _attr_assumed_state = True

    def __init__(self, bot: Fingerbot) -> None:
        super().__init__(bot)
        self._attr_unique_id = f"{bot.address}_hold"
        self._attr_device_info = bot.device_info

    async def async_added_to_hass(self) -> None:
        await super().async_added_to_hass()
        if last := await self.async_get_last_state():
            self.coordinator.held = last.state == STATE_ON

    @property
    def available(self) -> bool:
        """A failed battery read must not lock the switch."""
        return True

    @property
    def is_on(self) -> bool:
        return self.coordinator.held

    async def async_turn_on(self, **kwargs: Any) -> None:
        await self.coordinator.async_send(CMD_HOLD)

    async def async_turn_off(self, **kwargs: Any) -> None:
        await self.coordinator.async_send(CMD_RELEASE)
