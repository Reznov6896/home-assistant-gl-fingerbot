"""Presses, hold, battery, signal and errors, against a fake Fingerbot."""

import asyncio
from itertools import pairwise
from pathlib import Path
import re

from bleak.exc import BleakError
import pytest
from pytest_homeassistant.common import async_mock_service, mock_restore_cache
import yaml

from custom_components.gl_fingerbot import RESULT_FAILED, RESULT_OK, RESULT_PARTIAL
from homeassistant.config_entries import ConfigEntryState
from homeassistant.const import STATE_OFF, STATE_ON, STATE_UNKNOWN
from homeassistant.core import HomeAssistant, State
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import entity_registry as er
from homeassistant.setup import async_setup_component

from .conftest import (
    BATTERY,
    HOLD,
    LAST_PRESS,
    LAST_RESULT,
    PRESS,
    RETURN,
    SIGNAL,
    advertise,
    setup_bot,
)

README = (Path(__file__).parents[1] / "README.md").read_text(encoding="utf-8")
PRESS_75 = bytes.fromhex("0300bc02f401bf02")  # 700, 500, 703 ms


async def press(hass: HomeAssistant, entity_id: str = PRESS) -> None:
    await hass.services.async_call("button", "press", {"entity_id": entity_id}, blocking=True)


async def switch(hass: HomeAssistant, service: str) -> None:
    await hass.services.async_call("switch", service, {"entity_id": HOLD}, blocking=True)


async def test_first_read_waits_for_a_fresh_advert(hass: HomeAssistant, ble, client) -> None:
    """The advertisement remembered from before a restart doesn't count."""
    advertise(hass, age=30)
    await setup_bot(hass, in_range=False)
    await asyncio.sleep(0.1)  # time for the first read to start, if it wrongly would
    assert ble.connect.await_count == 0
    advertise(hass)
    await hass.async_block_till_done(wait_background_tasks=True)
    assert ble.connect.await_count == 1
    assert hass.states.get(BATTERY).state == "87"


async def test_battery_capped(hass: HomeAssistant, ble, client) -> None:
    client.battery = 101
    await setup_bot(hass)
    assert hass.states.get(BATTERY).state == "100"


async def test_press(hass: HomeAssistant, ble, client) -> None:
    """One 0x03 write with the options, then disconnect; the reply refreshes the battery."""
    await setup_bot(hass, {"angle": 75, "hold_time": 500})
    client.disconnected = False
    client.battery = 42
    await press(hass)
    assert client.writes == [PRESS_75]
    assert client.disconnected
    assert hass.states.get(LAST_RESULT).state == "ok"
    assert hass.states.get(LAST_PRESS).state != STATE_UNKNOWN
    assert hass.states.get(BATTERY).state == "42"


async def test_several_presses(hass: HomeAssistant, ble, client) -> None:
    """Each press waits for down + hold + up (300 + 100 + 303 ms) plus the pause (300 ms)."""
    await setup_bot(hass, {"angle": 15, "hold_time": 100, "presses": 3, "interval": 300})
    await press(hass)
    assert client.writes == [bytes.fromhex("03002c0164002f01")] * 3
    assert ble.connect.await_count == 2  # battery at setup, then one for the three presses
    gaps = [b - a for a, b in pairwise(client.write_times)]
    assert all(1.0 <= gap < 1.4 for gap in gaps), gaps


async def test_battery_measured_before_each_read(hass: HomeAssistant, ble, client) -> None:
    """The bot repeats its last measure until asked for a new one."""
    entry = await setup_bot(hass)
    assert hass.states.get(BATTERY).state == "87"
    client.battery = 69
    await entry.runtime_data.async_refresh()
    assert hass.states.get(BATTERY).state == "69"


async def test_battery_measured_once_the_finger_is_back(hass: HomeAssistant, ble, client) -> None:
    await setup_bot(hass, {"angle": 15, "hold_time": 100})
    await press(hass)
    assert len(client.measured_at) == 2  # setup, then the press
    assert client.measured_at[1] - client.write_times[0] >= 0.7  # 300 + 100 + 303 ms


async def test_no_battery_read_after_a_long_press(hass: HomeAssistant, ble, client) -> None:
    """Up to 60 s: the link isn't kept open that long just for the battery."""
    await setup_bot(hass, {"hold_time": 60000})
    client.disconnected = False
    async with asyncio.timeout(1):
        await press(hass)
    assert client.writes == [bytes.fromhex("0300200360ea2303")]
    assert client.disconnected
    assert len(client.measured_at) == 1
    assert hass.states.get(LAST_RESULT).state == "ok"


async def test_presses_wait_for_their_turn(hass: HomeAssistant, ble, client) -> None:
    """Three asked at once: three presses, each after the finger of the one before is back."""
    entry = await setup_bot(hass, {"angle": 15, "hold_time": 100})
    bot = entry.runtime_data
    await asyncio.gather(bot.async_press(), bot.async_press(), bot.async_press())
    assert len(client.writes) == 3
    gaps = [b - a for a, b in pairwise(client.write_times)]
    assert all(0.7 <= gap < 1.4 for gap in gaps), gaps
    assert hass.states.get(LAST_RESULT).state == "ok"


async def test_failed_press_does_not_drop_the_next(hass: HomeAssistant, ble, client) -> None:
    entry = await setup_bot(hass, {"angle": 15, "hold_time": 100})
    bot = entry.runtime_data
    client.gate = asyncio.Event()
    client.write_error = BleakError("gone")
    first = hass.async_create_task(bot.async_press())
    await client.writing.wait()
    second = hass.async_create_task(bot.async_press())
    await asyncio.sleep(0)
    client.gate.set()
    with pytest.raises(HomeAssistantError):
        await first
    client.write_error = None
    await second
    assert len(client.writes) == 1
    assert hass.states.get(LAST_RESULT).state == "ok"


@pytest.mark.usefixtures("entity_registry_enabled_by_default")
async def test_light_and_firm_press(hass: HomeAssistant, ble, client) -> None:
    """The KVM's 800 and 1000 ms, with the hold time of the options."""
    await setup_bot(hass, {"angle": 15, "hold_time": 100})
    await press(hass, "button.test_bot_light_press_90deg")
    await press(hass, "button.test_bot_firm_press_120deg")
    assert client.writes == [
        bytes.fromhex("0300200364002303"),
        bytes.fromhex("0300e8036400eb03"),
    ]


async def test_light_and_firm_press_off_by_default(
    hass: HomeAssistant, ble, client, entity_registry: er.EntityRegistry
) -> None:
    entry = await setup_bot(hass)
    off = {
        e.unique_id.split("_", 1)[1]
        for e in er.async_entries_for_config_entry(entity_registry, entry.entry_id)
        if e.disabled_by
    }
    assert off == {"light_press", "firm_press", "signal"}


async def test_hold_never_goes_further_than_the_options(hass: HomeAssistant, ble, client) -> None:
    """Hold down uses the angle the bot kept: after a firm press it would go to 120."""
    entry = await setup_bot(hass, {"angle": 75, "hold_time": 100})
    await entry.runtime_data.async_press(120)
    client.writes.clear()
    with pytest.raises(HomeAssistantError) as err:
        await switch(hass, "turn_on")
    assert err.value.translation_key == "hold_angle"
    assert err.value.translation_placeholders["kept"] == "120"
    assert err.value.translation_placeholders["angle"] == "75"
    assert client.writes == []
    assert hass.states.get(HOLD).state == STATE_OFF
    await press(hass)
    await switch(hass, "turn_on")
    assert client.writes[-1] == b"\x01"


async def test_hold_waits_for_the_press_and_release_cancels_it(
    hass: HomeAssistant, ble, client
) -> None:
    entry = await setup_bot(hass, {"angle": 15, "hold_time": 100})
    bot = entry.runtime_data
    presses = [hass.async_create_task(bot.async_press()) for _ in range(2)]
    await client.writing.wait()
    hold = hass.async_create_task(bot.async_hold())
    await asyncio.gather(*presses, hold)
    assert [w[0] for w in client.writes] == [3, 3, 1]  # in the order asked
    assert client.write_times[2] - client.write_times[1] >= 0.7
    assert hass.states.get(HOLD).state == STATE_ON
    await switch(hass, "turn_off")
    client.writes.clear()
    client.writing.clear()
    running = hass.async_create_task(bot.async_press())
    await client.writing.wait()
    hold = hass.async_create_task(bot.async_hold())
    await asyncio.sleep(0)
    await switch(hass, "turn_off")
    await asyncio.gather(running, hold)
    assert b"\x01" not in client.writes
    assert hass.states.get(HOLD).state == STATE_OFF


async def test_write_error(hass: HomeAssistant, ble, client) -> None:
    await setup_bot(hass)
    client.disconnected = False
    client.write_error = BleakError()
    with pytest.raises(HomeAssistantError) as err:
        await press(hass)
    assert err.value.translation_key == "ble_error"
    assert err.value.translation_placeholders["error"] == "BleakError"
    assert client.disconnected
    assert hass.states.get(LAST_RESULT).state == "failed"
    assert hass.states.get(LAST_PRESS).state == STATE_UNKNOWN


async def test_second_press_fails(hass: HomeAssistant, ble, client) -> None:
    """The first press was acknowledged: not "failed", and it counts as the last press."""
    client.kept = (300, 100, 303)
    await setup_bot(hass, {"angle": 15, "hold_time": 100, "presses": 2, "interval": 300})
    await switch(hass, "turn_on")
    client.writes.clear()
    client.write_error = BleakError("gone")
    client.fail_from = 1
    with pytest.raises(HomeAssistantError) as err:
        await press(hass)
    assert len(client.writes) == 1
    assert hass.states.get(LAST_RESULT).state == "partial"
    assert hass.states.get(LAST_PRESS).state != STATE_UNKNOWN
    assert hass.states.get(HOLD).state == STATE_OFF
    assert err.value.translation_key == "partial"
    assert err.value.translation_placeholders["done"] == "1"
    assert err.value.translation_placeholders["presses"] == "2"


async def test_out_of_range(hass: HomeAssistant, ble, client) -> None:
    await setup_bot(hass, in_range=False)
    with pytest.raises(HomeAssistantError) as err:
        await press(hass)
    assert err.value.translation_key == "out_of_range"
    assert client.writes == []
    assert hass.states.get(LAST_RESULT).state == "failed"


async def test_failed_battery_read_still_a_press(hass: HomeAssistant, ble, client) -> None:
    """The write was acknowledged: a failed read must not report an error."""
    await setup_bot(hass)
    client.read_error = BleakError("gone")
    await press(hass)
    assert len(client.writes) == 1
    assert hass.states.get(LAST_RESULT).state == "ok"


async def test_cancelled_press_disconnects(hass: HomeAssistant, ble, client) -> None:
    """A bot left connected stops advertising, so cancelling must disconnect too."""
    entry = await setup_bot(hass)
    client.disconnected = False
    client.gate = asyncio.Event()
    task = hass.async_create_task(entry.runtime_data.async_press())
    await client.writing.wait()  # connected, write in progress
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    assert client.disconnected
    assert hass.states.get(LAST_RESULT).state == "failed"  # it may have pressed, not confirmed
    client.gate = None
    await press(hass)  # not blocked
    assert hass.states.get(LAST_RESULT).state == "ok"


async def test_hold_release_return(hass: HomeAssistant, ble, client) -> None:
    """01 holds, 02 releases, 09 brings the finger back; a press ends up too."""
    await setup_bot(hass)
    await switch(hass, "turn_on")
    assert client.writes[-1] == b"\x01"
    assert hass.states.get(HOLD).state == STATE_ON
    await switch(hass, "turn_off")
    assert client.writes[-1] == b"\x02"
    assert hass.states.get(HOLD).state == STATE_OFF
    await switch(hass, "turn_on")
    await press(hass, RETURN)
    assert client.writes[-1] == b"\x09"
    assert hass.states.get(HOLD).state == STATE_OFF
    await switch(hass, "turn_on")
    await press(hass)
    assert client.writes[-1][0] == 0x03
    assert hass.states.get(HOLD).state == STATE_OFF


async def test_hold_failure_keeps_state(hass: HomeAssistant, ble, client) -> None:
    await setup_bot(hass)
    client.write_error = BleakError()
    with pytest.raises(HomeAssistantError):
        await switch(hass, "turn_on")
    assert hass.states.get(HOLD).state == STATE_OFF


async def test_state_kept_across_restarts(hass: HomeAssistant, ble, client) -> None:
    mock_restore_cache(
        hass,
        [
            State(LAST_PRESS, "2026-12-21T21:00:00+00:00"),
            State(LAST_RESULT, "failed"),
            State(HOLD, STATE_ON),
        ],
    )
    await setup_bot(hass)
    assert hass.states.get(LAST_PRESS).state == "2026-12-21T21:00:00+00:00"
    assert hass.states.get(LAST_RESULT).state == "failed"
    assert hass.states.get(HOLD).state == STATE_ON


@pytest.mark.usefixtures("entity_registry_enabled_by_default")
async def test_signal_follows_adverts(hass: HomeAssistant, ble, client) -> None:
    """The Fingerbot always sends the same data: only the signal changes."""
    await setup_bot(hass)
    assert hass.states.get(SIGNAL).state == "-70"
    for rssi in (-58, -64):
        advertise(hass, rssi=rssi)
        await hass.async_block_till_done()
        assert hass.states.get(SIGNAL).state == str(rssi)


async def test_signal_off_by_default(
    hass: HomeAssistant, ble, client, entity_registry: er.EntityRegistry
) -> None:
    await setup_bot(hass)
    assert entity_registry.async_get(SIGNAL).disabled_by is er.RegistryEntryDisabler.INTEGRATION
    assert hass.states.get(SIGNAL) is None


async def test_unload(hass: HomeAssistant, ble, client) -> None:
    entry = await setup_bot(hass)
    assert await hass.config_entries.async_unload(entry.entry_id)
    assert entry.state is ConfigEntryState.NOT_LOADED


async def test_cancelled_after_the_first_press(hass: HomeAssistant, ble, client) -> None:
    """A script stopped between two presses: the first one did happen."""
    entry = await setup_bot(hass, {"presses": 2, "interval": 5000})
    task = hass.async_create_task(entry.runtime_data.async_press())
    await client.writing.wait()
    assert len(client.writes) == 1
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    assert hass.states.get(LAST_RESULT).state == "partial"
    assert hass.states.get(LAST_PRESS).state != STATE_UNKNOWN


async def test_disconnect_that_never_ends(hass: HomeAssistant, ble, client, monkeypatch) -> None:
    """It must not hold the lock: every later press would wait until a restart."""
    await setup_bot(hass)
    monkeypatch.setattr("custom_components.gl_fingerbot.GATT_TIMEOUT", 0.05)

    async def stuck() -> None:
        await asyncio.Event().wait()

    monkeypatch.setattr(client, "disconnect", stuck)
    async with asyncio.timeout(6):
        await press(hass)
        await press(hass)
    assert len(client.writes) == 2


@pytest.mark.parametrize("fails", [False, True])
async def test_automation_of_the_readme(
    hass: HomeAssistant, ble, client, tmp_path, fails
) -> None:
    """The example presses with the real entity IDs, and tells when the press isn't confirmed."""
    hass.config.config_dir = str(tmp_path)  # automation makes its blueprints folder there
    await setup_bot(hass, {"angle": 75, "hold_time": 500})
    example = re.search(r"```yaml\n(alias: .*?)```", README, re.DOTALL)[1]
    example = example.replace("desk_pc", "test_bot")
    ids = set(re.findall(r"\b(?:button|sensor|switch)\.test_bot_\w+", example))
    assert ids == {PRESS, LAST_RESULT}
    assert all(hass.states.get(entity_id) for entity_id in ids)
    notes = async_mock_service(hass, "persistent_notification", "create")
    config = yaml.safe_load(example) | {"id": "example"}
    assert await async_setup_component(hass, "automation", {"automation": config})
    client.write_error = BleakError("link lost") if fails else None
    target = {"entity_id": "automation.desk_pc_power_on_in_the_morning"}
    await hass.services.async_call("automation", "trigger", target, blocking=True)
    await hass.async_block_till_done()
    await hass.services.async_call("automation", "turn_off", target, blocking=True)
    assert client.writes == ([] if fails else [PRESS_75])
    assert [n.data["message"] for n in notes] == (["Press not confirmed: failed"] if fails else [])


def test_readme_names_every_result() -> None:
    """The values an automation can compare to are the ones of the sensor."""
    listed = re.findall(r"`(\w+)`", re.search(r"^The result is (.*?)\.", README, re.MULTILINE)[1])
    assert listed == [RESULT_OK, RESULT_FAILED, RESULT_PARTIAL]
