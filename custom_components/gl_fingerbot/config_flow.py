"""Config flow: Bluetooth discovery (or pick from the list), then a name."""

from typing import Any

import voluptuous as vol

from homeassistant.components.bluetooth import (
    BluetoothServiceInfoBleak,
    async_discovered_service_info,
)
from homeassistant.config_entries import (
    ConfigEntry,
    ConfigFlow,
    ConfigFlowResult,
    OptionsFlow,
)
from homeassistant.const import CONF_ADDRESS, CONF_NAME
from homeassistant.core import callback
from homeassistant.helpers.selector import (
    NumberSelector,
    NumberSelectorConfig,
    NumberSelectorMode,
)

from . import (
    CONF_HOLD_TIME,
    CONF_PUSH_TIME,
    DEFAULT_HOLD_TIME,
    DEFAULT_PUSH_TIME,
    DOMAIN,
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
                    title=name, data={CONF_ADDRESS: self._address}
                )
            errors[CONF_NAME] = "empty_name"
        return self.async_show_form(
            step_id="name",
            data_schema=vol.Schema({vol.Required(CONF_NAME, default="Fingerbot"): str}),
            description_placeholders={"address": self._address},
            errors=errors,
        )


def _ms(low: int, high: int) -> NumberSelector:
    return NumberSelector(
        NumberSelectorConfig(
            min=low, max=high, step=1, unit_of_measurement="ms", mode=NumberSelectorMode.BOX
        )
    )


class FingerbotOptionsFlow(OptionsFlow):
    """Push time (angle) and hold time, read on every press: no reload needed."""

    async def async_step_init(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        if user_input is not None:
            return self.async_create_entry(
                data={key: int(value) for key, value in user_input.items()}
            )
        options = self.config_entry.options
        return self.async_show_form(
            step_id="init",
            data_schema=vol.Schema(
                {
                    vol.Required(
                        CONF_PUSH_TIME,
                        default=options.get(CONF_PUSH_TIME, DEFAULT_PUSH_TIME),
                    ): _ms(300, 1000),
                    vol.Required(
                        CONF_HOLD_TIME,
                        default=options.get(CONF_HOLD_TIME, DEFAULT_HOLD_TIME),
                    ): _ms(100, 10000),
                }
            ),
        )
