"""Buttons of the GL.iNet Fingerbot: press, and bring the finger back."""

from homeassistant.components.button import ButtonEntity
from homeassistant.const import EntityCategory
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from . import ANGLE_FIRM, ANGLE_LIGHT, CMD_RETURN, Fingerbot, FingerbotConfigEntry


async def async_setup_entry(
    hass: HomeAssistant,
    entry: FingerbotConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Add the buttons."""
    bot = entry.runtime_data
    async_add_entities(
        [
            FingerbotButton(bot),
            FingerbotPresetButton(bot, "light_press", ANGLE_LIGHT),
            FingerbotPresetButton(bot, "firm_press", ANGLE_FIRM),
            FingerbotReturnButton(bot),
        ]
    )


class FingerbotButton(ButtonEntity):
    """Not tied to the coordinator: a failed battery read must not lock the button."""

    _attr_has_entity_name = True
    _attr_translation_key = "press"

    def __init__(self, bot: Fingerbot) -> None:
        self._bot = bot
        self._attr_unique_id = f"{bot.address}_press"
        self._attr_device_info = bot.device_info

    async def async_press(self) -> None:
        """Press (up to ~15 s unless the link is kept: the bot only listens every ~10.7 s)."""
        await self._bot.async_press()


class FingerbotPresetButton(ButtonEntity):
    """The KVM's light and firm press, whatever the angle in the options.

    Off by default: the firm press can knock a badly stuck Fingerbot off its mount.
    """

    _attr_has_entity_name = True
    _attr_entity_registry_enabled_default = False

    def __init__(self, bot: Fingerbot, key: str, angle: int) -> None:
        self._bot = bot
        self._angle = angle
        self._attr_translation_key = key
        self._attr_unique_id = f"{bot.address}_{key}"
        self._attr_device_info = bot.device_info

    async def async_press(self) -> None:
        await self._bot.async_press(self._angle)


class FingerbotReturnButton(ButtonEntity):
    """Brings the finger back to rest, e.g. if it ever stays down."""

    _attr_has_entity_name = True
    _attr_translation_key = "return"
    _attr_entity_category = EntityCategory.CONFIG

    def __init__(self, bot: Fingerbot) -> None:
        self._bot = bot
        self._attr_unique_id = f"{bot.address}_return"
        self._attr_device_info = bot.device_info

    async def async_press(self) -> None:
        await self._bot.async_finger_up(CMD_RETURN)
