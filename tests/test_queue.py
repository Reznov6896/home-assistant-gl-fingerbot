"""Presses waiting for their turn: dropped, too late, cancelled, and random orders."""

import asyncio
import random
import time

from bleak.exc import BleakError
import pytest

import custom_components.gl_fingerbot as mod
from homeassistant.const import STATE_OFF, STATE_ON
from homeassistant.exceptions import HomeAssistantError
from homeassistant.util import dt as dt_util

from .conftest import HOLD, LAST_PRESS, LAST_RESULT, RETURN, setup_bot
from .test_init import press, switch

FAST = {"angle": 15, "hold_time": 100}  # one press = 0.7 s


async def finish(*tasks):
    return await asyncio.gather(*tasks, return_exceptions=True)


async def test_unload_drops_the_queue(hass, ble, client):
    """Unloaded: the press that was waiting must not go."""
    entry = await setup_bot(hass, FAST)
    bot = entry.runtime_data
    client.gate = asyncio.Event()
    first = hass.async_create_task(bot.async_press())
    await client.writing.wait()
    second = hass.async_create_task(bot.async_press())
    await asyncio.sleep(0)
    assert await hass.config_entries.async_unload(entry.entry_id)
    client.gate.set()
    await finish(first, second)
    assert len(client.writes) == 1


async def test_unload_stops_a_series(hass, ble, client):
    """Unloaded during a series: no more presses, and the bot is let go at once."""
    entry = await setup_bot(hass, {**FAST, "presses": 3, "interval": 1000})
    client.disconnected = False
    t = hass.async_create_task(entry.runtime_data.async_press())
    await client.writing.wait()
    await asyncio.sleep(0.1)
    assert await hass.config_entries.async_unload(entry.entry_id)
    await asyncio.sleep(0.2)
    let_go = client.disconnected
    await finish(t)
    assert (len(client.writes), let_go) == (1, True)


async def test_home_assistant_stop(hass, ble, client):
    """Home Assistant stops: nothing goes, and the bot is let go."""
    entry = await setup_bot(hass, FAST)
    bot = entry.runtime_data
    client.disconnected = False
    client.gate = asyncio.Event()
    first = hass.async_create_task(bot.async_press())
    await client.writing.wait()
    second = hass.async_create_task(bot.async_press())
    await asyncio.sleep(0)
    await hass.async_stop(force=True)
    client.gate.set()
    await finish(first, second)
    assert (client.writes, client.disconnected) == ([], True)


async def test_press_too_late(hass, ble, client, monkeypatch):
    """Out of reach for a while: a press asked long before doesn't go when it comes back."""
    monkeypatch.setattr(mod, "PRESS_MAX_WAIT", 0.5, raising=False)
    entry = await setup_bot(hass, FAST)
    bot = entry.runtime_data
    tries = 0

    async def connect(*a, **k):
        nonlocal tries
        tries += 1
        if tries == 1:
            await asyncio.sleep(1)
            raise BleakError("out of reach")
        return client

    ble.connect.side_effect = connect
    r = await finish(*(bot.async_press() for _ in range(3)))
    assert client.writes == []
    assert all(isinstance(x, HomeAssistantError) for x in r)
    ble.connect.side_effect = None
    await bot.async_press()  # not blocked
    assert len(client.writes) == 1


async def test_return_stops_a_series(hass, ble, client):
    """Bring the finger back during a series: at once, and the series stops."""
    entry = await setup_bot(hass, {**FAST, "presses": 3, "interval": 1000})
    t = hass.async_create_task(entry.runtime_data.async_press())
    await client.writing.wait()
    await asyncio.sleep(0.1)
    start = time.monotonic()
    await press(hass, RETURN)
    waited = time.monotonic() - start
    r = await finish(t)
    assert [w[0] for w in client.writes] == [3, 9]
    assert waited < 0.5
    assert isinstance(r[0], HomeAssistantError)
    assert hass.states.get(LAST_RESULT).state == "partial"


async def test_return_drops_the_queue(hass, ble, client):
    entry = await setup_bot(hass, {**FAST, "hold_time": 6000})
    bot = entry.runtime_data
    await bot.async_press()
    second = hass.async_create_task(bot.async_press())
    await asyncio.sleep(0.1)
    await press(hass, RETURN)
    async with asyncio.timeout(10):
        await finish(second)
    assert [w[0] for w in client.writes] == [3, 9]


async def test_press_after_a_return(hass, ble, client):
    """A 60 s press cut short: the next one doesn't wait for its end."""
    await setup_bot(hass, {**FAST, "hold_time": 60000})
    await press(hass)
    await press(hass, RETURN)
    async with asyncio.timeout(3):
        await press(hass)
    assert [w[0] for w in client.writes] == [3, 9, 3]


async def test_hold_then_script_stopped(hass, ble, client, monkeypatch):
    """The finger is down: the switch must say so, even if the script is stopped."""
    entry = await setup_bot(hass, {"angle": 90})
    start = asyncio.Event()

    async def slow():
        start.set()
        await asyncio.sleep(5)

    monkeypatch.setattr(client, "disconnect", slow)
    t = hass.async_create_task(entry.runtime_data.async_hold())
    await start.wait()
    t.cancel()
    await finish(t)
    assert client.writes == [b"\x01"]
    assert hass.states.get(HOLD).state == STATE_ON


async def test_release_then_script_stopped(hass, ble, client, monkeypatch):
    """The finger is back up: same thing, the switch must say so."""
    entry = await setup_bot(hass, {"angle": 90})
    await switch(hass, "turn_on")
    start = asyncio.Event()

    async def slow():
        start.set()
        await asyncio.sleep(5)

    monkeypatch.setattr(client, "disconnect", slow)
    t = hass.async_create_task(entry.runtime_data.async_finger_up(mod.CMD_RELEASE))
    await start.wait()
    t.cancel()
    await finish(t)
    assert client.writes == [b"\x01", b"\x02"]
    assert hass.states.get(HOLD).state == STATE_OFF


async def test_script_stopped_while_waiting(hass, ble, client):
    """A script stopped before its press is confirmed gives failed."""
    entry = await setup_bot(hass, {**FAST, "hold_time": 6000})
    bot = entry.runtime_data
    await bot.async_press()
    assert hass.states.get(LAST_RESULT).state == "ok"
    t = hass.async_create_task(bot.async_press())
    await asyncio.sleep(0.1)
    t.cancel()
    await finish(t)
    assert len(client.writes) == 1
    assert hass.states.get(LAST_RESULT).state == "failed"


async def test_time_of_the_last_press(hass, ble, client):
    """A series cut short: the time is the one of the confirmed press, not of the error."""
    await setup_bot(hass, {**FAST, "presses": 2, "interval": 1500})
    client.write_error = BleakError("gone")
    client.fail_from = 1
    start = dt_util.utcnow()
    with pytest.raises(HomeAssistantError):
        await press(hass)
    seen = dt_util.parse_datetime(hass.states.get(LAST_PRESS).state)
    assert (seen - start).total_seconds() < 1.1


async def test_unexpected_read_error(hass, ble, client):
    """The press is confirmed: an unexpected error on the read doesn't make it a failure."""
    await setup_bot(hass, FAST)
    client.read_error = OSError("dbus")
    await press(hass)
    assert hass.states.get(LAST_RESULT).state == "ok"


async def test_double_tap(hass, ble, client):
    entry = await setup_bot(hass, FAST)
    await asyncio.gather(*(entry.runtime_data.async_press() for _ in range(2)))
    assert [w[0] for w in client.writes] == [3, 3]


@pytest.mark.parametrize("seed", range(12))
async def test_random_orders(hass, ble, client, monkeypatch, seed):
    """Random orders, errors and stops: one connection at a time, always let go, never blocked."""
    monkeypatch.setattr(mod, "angle_to_ms", lambda a: 10)
    client.kept = (10, 5, 13)
    rng = random.Random(seed)
    entry = await setup_bot(hass, {"angle": 15, "hold_time": 5, "presses": 2, "interval": 5})
    bot = entry.runtime_data
    open_links = most = 0
    real_write, real_read = client.write_gatt_char, client.read_gatt_char

    def fault():
        x = rng.random()
        if x < 0.06:
            raise BleakError("random")
        if x < 0.09:
            raise RuntimeError("unexpected")

    async def connect(*a, **k):
        nonlocal open_links, most
        await asyncio.sleep(rng.random() * 0.01)
        fault()
        open_links += 1
        most = max(most, open_links)
        return client

    async def write(*a, **k):
        await asyncio.sleep(rng.random() * 0.005)
        fault()
        await real_write(*a, **k)

    async def read(*a, **k):
        await asyncio.sleep(rng.random() * 0.005)
        fault()
        return await real_read(*a, **k)

    async def close():
        nonlocal open_links
        open_links -= 1
        await asyncio.sleep(rng.random() * 0.005)

    ble.connect.side_effect = connect
    monkeypatch.setattr(client, "write_gatt_char", write)
    monkeypatch.setattr(client, "read_gatt_char", read)
    monkeypatch.setattr(client, "disconnect", close)
    tasks = []
    for _ in range(60):
        f = rng.choice(
            [bot.async_press] * 4
            + [bot.async_hold, bot._async_update_data, lambda: bot.async_finger_up(b"\x02")]
        )
        t = hass.async_create_task(f())
        tasks.append(t)
        if rng.random() < 0.4:
            hass.loop.call_later(rng.random() * 0.3, t.cancel)
        await asyncio.sleep(rng.random() * 0.02)
    async with asyncio.timeout(30):
        await finish(*tasks)
    assert (open_links, most) == (0, 1)
    assert not bot._lock.locked() and not bot._press_lock.locked()
    client.kept = (10, 5, 13)
    monkeypatch.setattr(client, "write_gatt_char", real_write)
    monkeypatch.setattr(client, "read_gatt_char", real_read)
    ble.connect.side_effect = None
    client.writes.clear()
    async with asyncio.timeout(5):
        await bot.async_press()
    assert len(client.writes) == 2
