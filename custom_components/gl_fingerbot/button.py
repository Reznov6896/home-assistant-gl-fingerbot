"""Press button of the GL.iNet Fingerbot."""

from homeassistant.components.button import ButtonEntity
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from . import Fingerbot, FingerbotConfigEntry


async def async_setup_entry(
    hass: HomeAssistant,
    entry: FingerbotConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Add the press button."""
    async_add_entities([FingerbotButton(entry.runtime_data)])


class FingerbotButton(ButtonEntity):
    """Not tied to the coordinator: a failed battery read must not lock the button."""

    _attr_has_entity_name = True
    _attr_translation_key = "press"

    def __init__(self, bot: Fingerbot) -> None:
        self._bot = bot
        self._attr_unique_id = f"{bot.address}_press"
        self._attr_device_info = bot.device_info

    async def async_press(self) -> None:
        """Press once (takes up to ~15 s: the bot only listens every ~10.7 s)."""
        await self._bot.async_press()
