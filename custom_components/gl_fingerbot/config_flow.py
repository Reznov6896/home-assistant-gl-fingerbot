"""Config flow: Bluetooth discovery (or pick from the list), then a name."""

from typing import Any

import voluptuous as vol

from homeassistant.components.bluetooth import (
    BluetoothServiceInfoBleak,
    async_discovered_service_info,
)
from homeassistant.config_entries import ConfigEntry, ConfigFlow, ConfigFlowResult, OptionsFlow
from homeassistant.const import CONF_ADDRESS, CONF_NAME
from homeassistant.core import callback
from homeassistant.helpers.selector import (
    BooleanSelector,
    NumberSelector,
    NumberSelectorConfig,
    NumberSelectorMode,
)

from . import (
    ANGLE_MAX,
    ANGLE_MIN,
    CONF_ANGLE,
    CONF_HOLD_TIME,
    CONF_INTERVAL,
    CONF_KEEP_CONNECTED,
    CONF_PRESSES,
    DEFAULT_ANGLE,
    DEFAULT_HOLD_TIME,
    DEFAULT_INTERVAL,
    DEFAULT_PRESSES,
    DOMAIN,
    HOLD_TIME_MAX,
    HOLD_TIME_MIN,
    options_angle,
)

LOCAL_NAME = "FGB-01"


class FingerbotConfigFlow(ConfigFlow, domain=DOMAIN):
    """Add one Fingerbot per config entry."""

    VERSION = 1
    _address: str

    @staticmethod
    @callback
    def async_get_options_flow(config_entry: ConfigEntry) -> OptionsFlow:
        return FingerbotOptionsFlow()

    async def async_step_bluetooth(
        self, discovery_info: BluetoothServiceInfoBleak
    ) -> ConfigFlowResult:
        await self.async_set_unique_id(discovery_info.address)
        self._abort_if_unique_id_configured()
        self._address = discovery_info.address
        self.context["title_placeholders"] = {"address": self._address}
        return await self.async_step_name()

    async def async_step_user(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        if user_input is not None:
            self._address = user_input[CONF_ADDRESS]
            await self.async_set_unique_id(self._address, raise_on_progress=False)
            self._abort_if_unique_id_configured()
            return await self.async_step_name()
        known = self._async_current_ids(include_ignore=False)
        found = {
            info.address: f"{info.name} ({info.address})"
            for info in async_discovered_service_info(self.hass, connectable=True)
            if info.name == LOCAL_NAME and info.address not in known
        }
        if not found:
            return self.async_abort(reason="no_devices_found")
        return self.async_show_form(
            step_id="user",
            data_schema=vol.Schema({vol.Required(CONF_ADDRESS): vol.In(found)}),
        )

    async def async_step_name(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        errors: dict[str, str] = {}
        if user_input is not None:
            if name := user_input[CONF_NAME].strip():
                return self.async_create_entry(
                    title=name,
                    data={CONF_ADDRESS: self._address},
                    options={CONF_ANGLE: DEFAULT_ANGLE},
                )
            errors[CONF_NAME] = "empty_name"
        return self.async_show_form(
            step_id="name",
            data_schema=vol.Schema({vol.Required(CONF_NAME, default="Fingerbot"): str}),
            description_placeholders={"address": self._address},
            errors=errors,
        )


def _number(low: int, high: int, unit: str) -> NumberSelector:
    return NumberSelector(
        NumberSelectorConfig(
            min=low, max=high, step=1, unit_of_measurement=unit, mode=NumberSelectorMode.BOX
        )
    )


class FingerbotOptionsFlow(OptionsFlow):
    """Angle, times, presses, connection: applied without a reload."""

    async def async_step_init(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        if user_input is not None:
            # Saved as an angle from now on: the old push_time key is dropped.
            return self.async_create_entry(
                data={
                    key: value if key == CONF_KEEP_CONNECTED else int(value)
                    for key, value in user_input.items()
                }
            )
        options = self.config_entry.options
        return self.async_show_form(
            step_id="init",
            data_schema=vol.Schema(
                {
                    vol.Required(
                        CONF_ANGLE, default=options_angle(options)
                    ): _number(ANGLE_MIN, ANGLE_MAX, "°"),
                    vol.Required(
                        CONF_HOLD_TIME,
                        default=options.get(CONF_HOLD_TIME, DEFAULT_HOLD_TIME),
                    ): _number(HOLD_TIME_MIN, HOLD_TIME_MAX, "ms"),
                    vol.Required(
                        CONF_PRESSES,
                        default=options.get(CONF_PRESSES, DEFAULT_PRESSES),
                    ): _number(1, 5, ""),
                    vol.Required(
                        CONF_INTERVAL,
                        default=options.get(CONF_INTERVAL, DEFAULT_INTERVAL),
                    ): _number(300, 5000, "ms"),
                    vol.Required(
                        CONF_KEEP_CONNECTED,
                        default=options.get(CONF_KEEP_CONNECTED, False),
                    ): BooleanSelector(),
                }
            ),
        )
