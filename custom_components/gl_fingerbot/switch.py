"""Hold switch of the GL.iNet Fingerbot: press and stay down until turned off."""

from typing import Any

from homeassistant.components.switch import SwitchEntity
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from . import CMD_HOLD, CMD_RELEASE, Fingerbot, FingerbotConfigEntry


async def async_setup_entry(
    hass: HomeAssistant,
    entry: FingerbotConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Add the hold switch."""
    async_add_entities([FingerbotHoldSwitch(entry.runtime_data)])


class FingerbotHoldSwitch(SwitchEntity):
    """The bot can't report whether it is down, so the state is assumed.

    It goes down to the angle the bot kept, i.e. the one of the last press.
    """

    _attr_has_entity_name = True
    _attr_translation_key = "hold"
    _attr_assumed_state = True
    _attr_is_on = False

    def __init__(self, bot: Fingerbot) -> None:
        self._bot = bot
        self._attr_unique_id = f"{bot.address}_hold"
        self._attr_device_info = bot.device_info

    async def async_turn_on(self, **kwargs: Any) -> None:
        await self._bot.async_send(CMD_HOLD)
        self._attr_is_on = True
        self.async_write_ha_state()

    async def async_turn_off(self, **kwargs: Any) -> None:
        await self._bot.async_send(CMD_RELEASE)
        self._attr_is_on = False
        self.async_write_ha_state()
