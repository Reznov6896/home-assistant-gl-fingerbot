"""Config flow (discovery, pick from the list, name) and options flow."""

import pytest
from pytest_homeassistant.common import MockConfigEntry

from custom_components.gl_fingerbot import DOMAIN
from homeassistant.config_entries import SOURCE_BLUETOOTH, SOURCE_USER
from homeassistant.const import CONF_ADDRESS, CONF_NAME
from homeassistant.core import HomeAssistant
from homeassistant.data_entry_flow import FlowResultType, InvalidData

from .conftest import ADDRESS, advertise, service_info

OTHER = "11:22:33:44:55:66"
REST = {"presses": 1, "interval": 1000, "keep_connected": False}


async def test_user_flow(hass: HomeAssistant) -> None:
    """Only FGB-01 devices are listed."""
    advertise(hass)
    advertise(hass, address=OTHER, name="Other")
    result = await hass.config_entries.flow.async_init(DOMAIN, context={"source": SOURCE_USER})
    assert result["type"] is FlowResultType.FORM and result["step_id"] == "user"
    assert list(result["data_schema"].schema[CONF_ADDRESS].container) == [ADDRESS]
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {CONF_ADDRESS: ADDRESS}
    )
    assert result["step_id"] == "name"
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {CONF_NAME: "  Test bot "}
    )
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert result["title"] == "Test bot"
    assert result["data"] == {CONF_ADDRESS: ADDRESS}
    assert result["result"].unique_id == ADDRESS
    # A new install starts at 75 degrees, and the options show it.
    assert result["options"] == {"angle": 75}
    options = await hass.config_entries.options.async_init(result["result"].entry_id)
    assert _defaults(options) == {"angle": 75, "hold_time": 500, **REST}


async def test_empty_name_refused(hass: HomeAssistant) -> None:
    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": SOURCE_BLUETOOTH}, data=service_info()
    )
    result = await hass.config_entries.flow.async_configure(result["flow_id"], {CONF_NAME: "   "})
    assert result["type"] is FlowResultType.FORM
    assert result["errors"] == {CONF_NAME: "empty_name"}


async def test_no_device(hass: HomeAssistant) -> None:
    advertise(hass, address=OTHER, name="Other")
    result = await hass.config_entries.flow.async_init(DOMAIN, context={"source": SOURCE_USER})
    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "no_devices_found"


async def test_bluetooth_discovery(hass: HomeAssistant) -> None:
    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": SOURCE_BLUETOOTH}, data=service_info()
    )
    assert result["type"] is FlowResultType.FORM and result["step_id"] == "name"
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {CONF_NAME: "Fingerbot"}
    )
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert result["data"] == {CONF_ADDRESS: ADDRESS}


async def test_already_configured(hass: HomeAssistant) -> None:
    MockConfigEntry(domain=DOMAIN, unique_id=ADDRESS, data={CONF_ADDRESS: ADDRESS}).add_to_hass(
        hass
    )
    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": SOURCE_BLUETOOTH}, data=service_info()
    )
    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "already_configured"


def _defaults(result) -> dict:
    return {key.schema: key.default() for key in result["data_schema"].schema}


async def test_options_flow(hass: HomeAssistant) -> None:
    """An install made before 0.3.0 without saved options keeps its 90 degrees."""
    entry = MockConfigEntry(domain=DOMAIN, unique_id=ADDRESS, data={CONF_ADDRESS: ADDRESS})
    entry.add_to_hass(hass)
    result = await hass.config_entries.options.async_init(entry.entry_id)
    assert result["type"] is FlowResultType.FORM
    assert _defaults(result) == {"angle": 90, "hold_time": 500, **REST}
    result = await hass.config_entries.options.async_configure(
        result["flow_id"],
        {
            "angle": 75.0,
            "hold_time": 500.0,
            "presses": 2.0,
            "interval": 1500.0,
            "keep_connected": True,
        },
    )
    assert result["type"] is FlowResultType.CREATE_ENTRY
    options = dict(entry.options)
    assert options.pop("keep_connected") is True
    assert options == {"angle": 75, "hold_time": 500, "presses": 2, "interval": 1500}
    assert all(type(value) is int for value in options.values())


async def test_options_flow_from_0_1_0(hass: HomeAssistant) -> None:
    """Options saved by 0.1.0 (push time in ms) show as an angle, then are replaced."""
    entry = MockConfigEntry(
        domain=DOMAIN,
        unique_id=ADDRESS,
        data={CONF_ADDRESS: ADDRESS},
        options={"push_time": 700, "hold_time": 400},
    )
    entry.add_to_hass(hass)
    result = await hass.config_entries.options.async_init(entry.entry_id)
    assert _defaults(result) == {"angle": 75, "hold_time": 400, **REST}
    await hass.config_entries.options.async_configure(result["flow_id"], _defaults(result))
    assert entry.options == {"angle": 75, "hold_time": 400, **REST}


@pytest.mark.parametrize(
    "bad",
    [
        {"angle": 121},
        {"angle": 14},
        {"presses": 6},
        {"hold_time": 50},
        {"hold_time": 60001},
        {"interval": 100},
    ],
)
async def test_options_limits(hass: HomeAssistant, bad: dict) -> None:
    """Never past the KVM's firm press (120 degrees) or its 60 s, at most 5 presses."""
    entry = MockConfigEntry(domain=DOMAIN, unique_id=ADDRESS, data={CONF_ADDRESS: ADDRESS})
    entry.add_to_hass(hass)
    result = await hass.config_entries.options.async_init(entry.entry_id)
    with pytest.raises(InvalidData):
        await hass.config_entries.options.async_configure(
            result["flow_id"], {**_defaults(result), **bad}
        )
