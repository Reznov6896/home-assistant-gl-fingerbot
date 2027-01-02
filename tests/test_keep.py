"""The "keep connected" option: off, on, and every way the link can drop."""

import asyncio
from itertools import pairwise
import logging
import random
import time
from unittest.mock import patch

from bleak.exc import BleakError
import pytest

import custom_components.gl_fingerbot as mod
from homeassistant.components import bluetooth
from homeassistant.exceptions import HomeAssistantError

from .conftest import (
    BATTERY,
    HOLD,
    LAST_RESULT,
    RETURN,
    FakeClient,
    advertise,
    service_info,
    setup_bot,
)
from .test_init import press, switch

FAST = {"angle": 15, "hold_time": 100}  # one press = 0.7 s
KEEP = {**FAST, "keep_connected": True}


class Link(FakeClient):
    """One connection to the fake Fingerbot. What the bot gets is in radio.moves."""

    def __init__(self, radio, on_disconnect) -> None:
        super().__init__()
        self.radio, self.on_disconnect = radio, on_disconnect
        self.is_connected = True
        self.battery = radio.battery

    async def write_gatt_char(self, char, data, response=True) -> None:
        if not self.is_connected:
            raise BleakError("Not connected")
        if data != b"\x0a":
            self.radio.moves.append(bytes(data))
            self.radio.moved.set()
            await self.radio.answer()
        await super().write_gatt_char(char, data, response)

    async def disconnect(self) -> None:
        await super().disconnect()
        self.drop()

    def drop(self) -> None:
        if self.is_connected:
            self.is_connected = False
            self.radio.open -= 1
            if self.on_disconnect:
                self.on_disconnect(self)


class Radio:
    """The air around the fake Fingerbot: silent while connected, unless `chatty` (the real one)."""

    def __init__(self, hass) -> None:
        self.hass = hass
        self.links: list[Link] = []
        self.tries: list[float] = []
        self.moves: list[bytes] = []
        self.moved = asyncio.Event()
        self.open = self.most = 0
        self.battery = 87
        self.known = True  # Home Assistant forgets a bot it hasn't heard for a while
        self.chatty = False  # also advertise while connected, like the real one
        self.before_connect = None
        self.on_answer = None

    async def answer(self) -> None:
        if self.on_answer:
            await self.on_answer()

    async def connect(self, cls, device, name, disconnected_callback=None, **kwargs) -> Link:
        self.tries.append(time.monotonic())
        if self.before_connect:
            await self.before_connect()
        link = Link(self, disconnected_callback)
        self.links.append(link)
        self.open += 1
        self.most = max(self.most, self.open)
        return link

    async def advertise(self) -> None:
        """One advertisement, if it still sends them, then time for what follows."""
        if self.chatty or not self.open:
            self.known = True
            advertise(self.hass)
        await asyncio.sleep(0.01)

    async def advertise_for(self, seconds: float) -> None:
        end = time.monotonic() + seconds
        while time.monotonic() < end:
            await self.advertise()

    async def advertise_until(self, event: asyncio.Event) -> None:
        async with asyncio.timeout(2):
            while not event.is_set():
                await self.advertise()


@pytest.fixture
def radio(hass, monkeypatch):
    """Short delays, and connections made by the fake radio."""
    for name, value in (
        ("KEEP_RETRY_MIN", 0.05),
        ("KEEP_RETRY_MAX", 0.4),
        ("KEEP_STABLE", 0.3),
        ("KEEP_ADVERT_WAIT", 0.5),
        ("KEEP_SILENCE", 0.2),
    ):
        monkeypatch.setattr(mod, name, value, raising=False)
    radio = Radio(hass)
    real = bluetooth.async_ble_device_from_address
    with (
        patch.object(mod, "establish_connection", radio.connect),
        patch.object(
            bluetooth,
            "async_ble_device_from_address",
            lambda *a, **k: real(*a, **k) if radio.known else None,
        ),
    ):
        yield radio


async def setup_kept(hass, radio, options=None):
    """Set up with the option on, until the link is there."""
    entry = await setup_bot_running(hass, options or KEEP)
    await radio.advertise()
    for _ in range(100):
        if hass.states.get(BATTERY).state == "87":
            break
        await asyncio.sleep(0.01)
    assert (len(radio.links), radio.open) == (1, 1)
    return entry


async def setup_bot_running(hass, options):
    """Like setup_bot, but the keeper never ends, so don't wait for background tasks."""
    advertise(hass, age=30)
    return await setup_bot(hass, options, in_range=False)


async def stable(seconds=0.35):
    """Longer than KEEP_STABLE."""
    await asyncio.sleep(seconds)


@pytest.mark.parametrize("options", [FAST, {**FAST, "keep_connected": False}])
async def test_off(hass, radio, close_stale, options) -> None:
    """Not saved or off: one connection per press, closed after it, none in between."""
    async with asyncio.timeout(10):  # a link that is kept never ends
        entry = await setup_bot(hass, options)
    assert (len(radio.links), radio.open) == (1, 0)  # battery at setup
    for done in (2, 3):
        await press(hass)
        assert (len(radio.links), radio.open) == (done, 0)
    await radio.advertise_for(0.5)
    assert len(radio.links) == 3
    assert all(link.on_disconnect is None for link in radio.links)
    assert close_stale.await_count == 0
    assert await hass.config_entries.async_unload(entry.entry_id)


async def test_link_stays_open(hass, radio) -> None:
    """Two presses in a row and a battery read: one connection for all of it."""
    entry = await setup_kept(hass, radio)
    bot = entry.runtime_data
    await asyncio.gather(bot.async_press(), bot.async_press())
    radio.links[0].battery = 42
    await bot.async_refresh()
    assert [m[0] for m in radio.moves] == [3, 3]
    assert radio.links[0].write_times[1] - radio.links[0].write_times[0] >= 0.7
    assert (len(radio.links), radio.open) == (1, 1)
    assert hass.states.get(BATTERY).state == "42"


async def test_heard_while_connected(hass, radio) -> None:
    """The real one keeps advertising on a kept link: no second connection, nothing sent."""
    radio.chatty = True
    await setup_kept(hass, radio)
    sent = len(radio.moves)
    await radio.advertise_for(0.5)
    assert (len(radio.links), radio.open, radio.most) == (1, 1, 1)
    assert len(radio.moves) == sent
    await press(hass)
    assert (len(radio.links), len(radio.moves)) == (1, sent + 1)


async def test_taken_back_after_a_drop(hass, radio) -> None:
    """At the first advertisement, and nothing is sent to the bot."""
    await setup_kept(hass, radio)
    await stable()
    radio.links[0].drop()
    await asyncio.sleep(0.1)
    assert len(radio.tries) == 1  # not before it advertises
    await radio.advertise_for(0.03)
    assert (len(radio.links), radio.open) == (2, 1)
    assert radio.moves == []


@pytest.mark.parametrize("connects", [True, False])
async def test_waits_longer_each_time(hass, radio, caplog, connects) -> None:
    """Dropped at once, or never connects: tries further and further apart, and a quiet log."""
    await setup_kept(hass, radio)
    await stable()
    caplog.clear()
    caplog.set_level(logging.INFO, logger=mod.__name__)

    async def refuse():
        if not connects:
            raise BleakError("refused")
        hass.loop.call_later(0.01, lambda: radio.links[-1].drop())

    radio.before_connect = refuse
    radio.tries.clear()
    radio.links[0].drop()
    await radio.advertise_for(2)
    gaps = [b - a for a, b in pairwise(radio.tries)]
    assert 4 <= len(gaps) <= 8, gaps
    assert gaps[0] < 0.15 and gaps[1] > gaps[0] and gaps[2] > gaps[1]
    assert all(0.35 < gap < 0.6 for gap in gaps[4:]), gaps  # KEEP_RETRY_MAX
    assert [r for r in caplog.records if r.name == mod.__name__] == []


async def test_out_of_range_costs_nothing(hass, radio, close_stale) -> None:
    """No advertisement, no try. BlueZ is only asked for an old link now and then."""
    await setup_kept(hass, radio)
    await stable()
    before = close_stale.await_count
    radio.links[0].drop()
    await asyncio.sleep(0.7)
    assert len(radio.tries) == 1
    assert 2 <= close_stale.await_count - before <= 4
    await radio.advertise_for(0.03)
    assert radio.open == 1


async def test_link_left_by_a_crash(hass, radio, close_stale) -> None:
    """Home Assistant killed: BlueZ may still hold the bot, and nothing is heard from it."""
    order = []

    async def closed(address):
        order.append("close")

    async def connecting():
        order.append("connect")

    close_stale.side_effect = closed
    radio.before_connect = connecting
    await setup_kept(hass, radio)
    assert order == ["close", "connect"]


async def test_press_while_reconnecting(hass, radio) -> None:
    """It waits for the connection under way and goes once, on that one."""
    entry = await setup_kept(hass, radio)
    await stable()
    go, started = asyncio.Event(), asyncio.Event()

    async def slow():
        started.set()
        await go.wait()

    radio.before_connect = slow
    radio.links[0].drop()
    await radio.advertise_until(started)
    asked = [hass.async_create_task(entry.runtime_data.async_press()) for _ in range(2)]
    await asyncio.sleep(0.1)
    assert radio.moves == []
    go.set()
    await asyncio.gather(*asked)
    assert [m[0] for m in radio.moves] == [3, 3]
    assert (len(radio.tries), radio.open) == (2, 1)


async def test_press_when_the_reconnection_fails(hass, radio) -> None:
    """The press then makes its own connection."""
    entry = await setup_kept(hass, radio)
    await stable()
    started = asyncio.Event()

    async def once():
        if not started.is_set():
            started.set()
            await asyncio.sleep(0.1)
            raise BleakError("refused")

    radio.before_connect = once
    radio.links[0].drop()
    await radio.advertise_until(started)
    await entry.runtime_data.async_press()
    assert [m[0] for m in radio.moves] == [3]
    assert radio.open == 1


async def test_press_just_after_a_drop(hass, radio) -> None:
    """Home Assistant has forgotten the bot: wait for its next advertisement, don't give up."""
    entry = await setup_kept(hass, radio)
    radio.known = False
    radio.links[0].drop()
    asked = hass.async_create_task(entry.runtime_data.async_press())
    await asyncio.sleep(0.2)
    assert not asked.done()
    await radio.advertise()
    await asked
    assert [m[0] for m in radio.moves] == [3]


async def test_press_out_of_range(hass, radio) -> None:
    entry = await setup_kept(hass, radio)
    radio.known = False
    radio.links[0].drop()
    with pytest.raises(HomeAssistantError) as err:
        await entry.runtime_data.async_press()
    assert err.value.translation_key == "out_of_range"
    await radio.advertise_for(0.5)
    assert radio.open == 1
    assert radio.moves == []  # it said failed: it doesn't go later


async def test_queue_on_a_silent_bot(hass, radio) -> None:
    """The wait counts from the request: nothing is left to go when the bot comes back."""
    entry = await setup_kept(hass, radio)
    radio.known = False
    radio.links[0].drop()
    asked = [hass.async_create_task(entry.runtime_data.async_press()) for _ in range(4)]
    await asyncio.sleep(0.7)  # KEEP_ADVERT_WAIT is 0.5
    assert all(task.done() for task in asked)
    results = await asyncio.gather(*asked, return_exceptions=True)
    assert {err.translation_key for err in results} == {"out_of_range"}
    await radio.advertise_for(0.5)
    assert (radio.open, radio.moves) == (1, [])


@pytest.mark.parametrize("how", ["unload", "stop", "option"])
async def test_lets_go_while_a_press_waits(hass, radio, how) -> None:
    """Not held up by a press that waits for an advertisement; that press fails."""
    entry = await setup_kept(hass, radio)
    radio.known = False
    radio.links[0].drop()
    asked = hass.async_create_task(entry.runtime_data.async_press())
    await asyncio.sleep(0.05)
    async with asyncio.timeout(0.3):
        if how == "unload":
            assert await hass.config_entries.async_unload(entry.entry_id)
        elif how == "stop":
            await hass.async_stop(force=True)
        else:
            hass.config_entries.async_update_entry(entry, options=FAST)
        with pytest.raises(HomeAssistantError):
            await asked
    assert (radio.open, radio.moves) == (0, [])


async def test_stop_ends_a_series(hass, radio) -> None:
    """Home Assistant stops between two presses: the rest of the series isn't sent."""
    entry = await setup_kept(hass, radio, {**KEEP, "presses": 5})
    asked = hass.async_create_task(entry.runtime_data.async_press())
    await radio.moved.wait()
    async with asyncio.timeout(1):
        await hass.async_stop(force=True)
    with pytest.raises(HomeAssistantError):
        await asked
    assert (radio.open, len(radio.moves)) == (0, 1)


async def test_unload_while_a_press_connects(hass, radio, monkeypatch) -> None:
    """Not held up by a connection that never ends, and the press isn't sent afterwards."""
    monkeypatch.setattr(mod, "KEEP_LET_GO", 0.1, raising=False)
    entry = await setup_kept(hass, radio)
    reached, go = asyncio.Event(), asyncio.Event()

    async def slow():
        reached.set()
        await go.wait()

    radio.before_connect = slow
    radio.links[0].drop()
    asked = hass.async_create_task(entry.runtime_data.async_press())
    await reached.wait()
    async with asyncio.timeout(0.5):
        assert await hass.config_entries.async_unload(entry.entry_id)
    go.set()
    with pytest.raises(HomeAssistantError):
        await asked
    assert (radio.open, radio.moves) == (0, [])


async def test_scanner_that_only_listens(hass, radio) -> None:
    """Heard by a scanner that can't connect: a press keeps waiting for one that can."""
    entry = await setup_kept(hass, radio)
    radio.known = False
    radio.links[0].drop()
    asked = hass.async_create_task(entry.runtime_data.async_press())
    await asyncio.sleep(0.05)
    info = service_info()
    info.connectable = False
    entry.runtime_data.async_advertisement(info)
    await asyncio.sleep(0.05)
    assert not asked.done()
    await radio.advertise()
    await asked
    assert len(radio.moves) == 1


async def test_connected_too_late(hass, radio, monkeypatch) -> None:
    """The link took longer than a press may wait: it isn't sent."""
    entry = await setup_kept(hass, radio)
    monkeypatch.setattr(mod, "PRESS_MAX_WAIT", 0.2)

    async def slow():
        await asyncio.sleep(0.3)

    radio.before_connect = slow
    radio.links[0].drop()
    with pytest.raises(HomeAssistantError) as err:
        await entry.runtime_data.async_press()
    assert err.value.translation_key == "too_late"
    assert radio.moves == []


@pytest.mark.parametrize("how", ["release", "return"])
async def test_finger_up_on_a_dead_link(hass, radio, monkeypatch, how) -> None:
    """The kept link is dead and nobody knows yet: the finger still comes back up."""
    await setup_kept(hass, radio, {**KEEP, "angle": 90})
    await switch(hass, "turn_on")

    async def dead(*args, **kwargs):
        raise BleakError("dead")

    monkeypatch.setattr(radio.links[0], "write_gatt_char", dead)
    if how == "release":
        await switch(hass, "turn_off")
    else:
        await press(hass, RETURN)
    assert radio.moves[-1] == (b"\x02" if how == "release" else b"\x09")
    assert (len(radio.links), radio.open) == (2, 1)
    assert hass.states.get(HOLD).state == "off"


async def test_finger_up_when_the_disconnect_breaks_too(hass, radio, monkeypatch) -> None:
    """Closing the dead link fails in its own way: the second try still goes."""
    await setup_kept(hass, radio, {**KEEP, "angle": 90})
    await switch(hass, "turn_on")

    async def dead(*args, **kwargs):
        raise BleakError("dead")

    async def broken():
        radio.links[0].drop()
        raise RuntimeError("D-Bus closed")

    monkeypatch.setattr(radio.links[0], "write_gatt_char", dead)
    monkeypatch.setattr(radio.links[0], "disconnect", broken)
    await switch(hass, "turn_off")
    assert radio.moves[-1] == b"\x02"
    assert hass.states.get(HOLD).state == "off"


async def test_press_asked_while_a_release_fails(hass, radio, monkeypatch) -> None:
    """The second try of the release must not cut short a long press asked after it."""
    await setup_kept(hass, radio, {**KEEP, "angle": 90, "hold_time": 6000})
    await switch(hass, "turn_on")
    sent, fail = asyncio.Event(), asyncio.Event()

    async def dead(*args, **kwargs):
        sent.set()
        await fail.wait()
        raise BleakError("dead")

    monkeypatch.setattr(radio.links[0], "write_gatt_char", dead)
    release = hass.async_create_task(switch(hass, "turn_off"))
    await sent.wait()
    pressing = hass.async_create_task(press(hass))
    await asyncio.sleep(0.02)
    fail.set()
    await asyncio.gather(release, pressing)
    assert [move[0] for move in radio.moves] == [1, 3]
    assert hass.states.get(HOLD).state == "off"


async def test_press_ends_the_wait_of_the_keeper(hass, radio, monkeypatch) -> None:
    """A press took the link back during a long wait: its next drop is dealt with at once."""
    monkeypatch.setattr(mod, "KEEP_RETRY_MIN", 5)
    monkeypatch.setattr(mod, "KEEP_RETRY_MAX", 5)
    await setup_kept(hass, radio)
    radio.links[0].drop()  # too soon: the keeper waits 5 seconds
    await asyncio.sleep(0.05)
    await press(hass)
    assert len(radio.links) == 2
    await stable()
    radio.links[1].drop()
    await radio.advertise_for(0.1)
    assert (len(radio.links), radio.open) == (3, 1)


@pytest.mark.parametrize("also_new", [False, True])
@pytest.mark.parametrize("what", ["battery", "hold"])
async def test_dead_link_tried_once_more(hass, radio, monkeypatch, what, also_new) -> None:
    """Battery and Hold down get a second try on a new link, and only one."""
    entry = await setup_kept(hass, radio, {**KEEP, "angle": 90})

    async def dead(*args, **kwargs):
        raise BleakError("dead")

    target = FakeClient if also_new else radio.links[0]
    monkeypatch.setattr(target, "read_gatt_char", dead)
    if what == "battery":
        radio.battery = 50
        await entry.runtime_data.async_refresh()
        assert hass.states.get(BATTERY).state == ("unavailable" if also_new else "50")
    elif also_new:
        with pytest.raises(HomeAssistantError):
            await switch(hass, "turn_on")
        assert (radio.moves, hass.states.get(HOLD).state) == ([], "off")
    else:
        await switch(hass, "turn_on")
        assert (radio.moves, hass.states.get(HOLD).state) == ([b"\x01"], "on")
    assert len(radio.tries) == 2


async def test_unload_when_the_disconnect_breaks(hass, radio, monkeypatch) -> None:
    """Any error: the entry is unloaded all the same, not left half way."""
    entry = await setup_kept(hass, radio)

    async def broken():
        raise RuntimeError("D-Bus closed")

    monkeypatch.setattr(radio.links[0], "disconnect", broken)
    assert await hass.config_entries.async_unload(entry.entry_id)


@pytest.mark.parametrize("how", ["error", "drop", "timeout", "cancelled"])
async def test_no_answer_never_sent_again(hass, radio, monkeypatch, how) -> None:
    """The bot got the press, the answer is lost: one press, an error, and a new link."""
    entry = await setup_kept(hass, radio)
    monkeypatch.setattr(mod, "GATT_TIMEOUT", 0.2)

    async def lost():
        if how == "drop":
            radio.links[0].drop()
        if how in ("error", "drop"):
            raise BleakError("lost")
        await asyncio.Event().wait()

    radio.on_answer = lost
    asked = hass.async_create_task(entry.runtime_data.async_press())
    await radio.moved.wait()
    if how == "cancelled":
        asked.cancel()
    with pytest.raises((HomeAssistantError, asyncio.CancelledError)):
        await asked
    assert hass.states.get(LAST_RESULT).state == "failed"
    assert not radio.links[0].is_connected  # nothing can be delivered late on it
    radio.on_answer = None
    await radio.advertise_for(0.3)
    assert radio.open == 1
    assert len(radio.moves) == 1
    await entry.runtime_data.async_press()  # the next one goes, once
    assert len(radio.moves) == 2


async def test_series_cut_by_a_drop(hass, radio) -> None:
    """Partly done, and the rest isn't sent once the link is back."""
    entry = await setup_kept(hass, radio, {**KEEP, "presses": 3, "interval": 300})
    asked = hass.async_create_task(entry.runtime_data.async_press())
    await radio.moved.wait()
    await asyncio.sleep(0.05)
    radio.links[0].drop()
    with pytest.raises(HomeAssistantError):
        await asked
    await radio.advertise_for(0.3)
    assert radio.open == 1
    assert len(radio.moves) == 1
    assert hass.states.get(LAST_RESULT).state == "partial"


async def test_return_stops_a_series_on_the_same_link(hass, radio) -> None:
    entry = await setup_kept(hass, radio, {**KEEP, "presses": 3})
    asked = hass.async_create_task(entry.runtime_data.async_press())
    await radio.moved.wait()
    async with asyncio.timeout(0.5):
        await press(hass, RETURN)
    await asyncio.gather(asked, return_exceptions=True)
    assert [m[0] for m in radio.moves] == [3, 9]
    assert (len(radio.links), radio.open) == (1, 1)


async def test_hold_and_release(hass, radio) -> None:
    await setup_kept(hass, radio, {**KEEP, "angle": 90})
    await switch(hass, "turn_on")
    assert hass.states.get(HOLD).state == "on"
    await switch(hass, "turn_off")
    assert radio.moves == [b"\x01", b"\x02"]
    assert (len(radio.links), radio.open) == (1, 1)


@pytest.mark.parametrize("busy", [False, True])
@pytest.mark.parametrize("how", ["unload", "stop", "option"])
async def test_lets_go(hass, radio, how, busy) -> None:
    """Unloaded, stopped or turned off: link closed, even during a press, and not taken again."""
    entry = await setup_kept(hass, radio)
    asked = None
    if busy:
        asked = hass.async_create_task(entry.runtime_data.async_press())
        await radio.moved.wait()
    if how == "unload":
        assert await hass.config_entries.async_unload(entry.entry_id)
    elif how == "stop":
        await hass.async_stop(force=True)
    else:
        hass.config_entries.async_update_entry(
            entry, options={**entry.options, "keep_connected": False}
        )
    if asked:
        await asyncio.gather(asked, return_exceptions=True)
    await asyncio.sleep(0.05)
    assert radio.open == 0
    assert len(radio.moves) == busy
    if how != "stop":
        await radio.advertise_for(0.5)
        assert (len(radio.links), radio.open) == (1, 0)


async def test_unload_while_reconnecting(hass, radio) -> None:
    entry = await setup_kept(hass, radio)
    await stable()
    started = asyncio.Event()

    async def slow():
        started.set()
        await asyncio.sleep(0.2)

    radio.before_connect = slow
    radio.links[0].drop()
    await radio.advertise_until(started)
    assert await hass.config_entries.async_unload(entry.entry_id)
    await asyncio.sleep(0.3)
    assert radio.open == 0


async def test_turned_on_without_a_reload(hass, radio) -> None:
    entry = await setup_bot(hass, FAST)
    assert radio.open == 0
    hass.config_entries.async_update_entry(entry, options=KEEP)
    await radio.advertise_for(0.05)
    assert radio.open == 1
    # Another option changed: same link.
    hass.config_entries.async_update_entry(entry, options={**KEEP, "angle": 20})
    await radio.advertise_for(0.05)
    assert (len(radio.links), radio.open) == (2, 1)


@pytest.mark.parametrize("seed", range(12))
async def test_random_drops(hass, radio, monkeypatch, seed) -> None:
    """Drops, refusals, lost answers and stopped scripts: never twice, never two links."""
    monkeypatch.setattr(mod, "angle_to_ms", lambda a: 10)
    rng = random.Random(seed)
    entry = await setup_kept(hass, radio, {**KEEP, "hold_time": 5})
    bot = entry.runtime_data

    async def before_connect():
        await asyncio.sleep(rng.random() * 0.02)
        if rng.random() < 0.2:
            raise BleakError("refused")

    async def answer():
        await asyncio.sleep(rng.random() * 0.01)
        if rng.random() < 0.1:
            raise BleakError("lost")

    radio.before_connect, radio.on_answer = before_connect, answer
    sent: list[tuple[int, str]] = []
    real_write = bot._write

    async def write(client, command):
        """Which press each order belongs to."""
        if command[0] == 0x03:
            sent.append(id(asyncio.current_task()))
        await real_write(client, command)

    monkeypatch.setattr(bot, "_write", write)
    asked = []
    for _ in range(50):
        task = hass.async_create_task(bot.async_press())
        asked.append(task)
        if rng.random() < 0.15:
            hass.loop.call_later(rng.random() * 0.3, task.cancel)
        if rng.random() < 0.3 and radio.links[-1].is_connected:
            hass.loop.call_later(rng.random() * 0.05, radio.links[-1].drop)
        await radio.advertise()
    waiting = asyncio.gather(*asked, return_exceptions=True)
    async with asyncio.timeout(30):
        while not waiting.done():
            await radio.advertise()
    for task, result in zip(asked, await waiting, strict=True):
        times = sent.count(id(task))
        assert times == 1 if result is None else times <= 1
    assert radio.most == 1
    assert len([m for m in radio.moves if m[0] == 0x03]) <= len(sent)
    radio.before_connect = radio.on_answer = None
    await radio.advertise_for(0.6)
    assert radio.open == 1  # and the link is back
    assert not bot._lock.locked() and not bot._press_lock.locked()
