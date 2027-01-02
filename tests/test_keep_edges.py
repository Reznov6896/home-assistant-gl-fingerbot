"""The kept connection: option off and on, finger up during a long press, unload."""
import asyncio
import signal
import traceback

from bleak.exc import BleakError
import pytest

from .conftest import RETURN
from .test_init import press, switch
from .test_keep import KEEP, radio, setup_kept  # noqa: F401


async def test_a_off_then_on(hass, radio) -> None:  # noqa: F811
    """Option off, then on again, no reload: the loop must stay alive."""
    entry = await setup_kept(hass, radio)

    def frozen(_sig, frame):
        ours = [s for s in traceback.format_stack(frame) if "gl_fingerbot/__init__" in s]
        raise AssertionError("the loop is frozen: " + "".join(ours))

    signal.signal(signal.SIGALRM, frozen)
    signal.alarm(8)
    hass.config_entries.async_update_entry(entry, options={**KEEP, "keep_connected": False})
    await asyncio.sleep(0.1)
    assert radio.open == 0
    hass.config_entries.async_update_entry(entry, options=KEEP)
    await asyncio.sleep(0.1)
    await radio.advertise_for(0.1)
    signal.alarm(0)
    assert radio.open == 1


@pytest.mark.parametrize("how", ["release", "return"])
async def test_b_finger_up_during_the_write_of_a_long_press(hass, radio, how) -> None:  # noqa: F811
    """Asked while a 6 s press is being acknowledged: it must still be sent."""
    await setup_kept(hass, radio, {**KEEP, "hold_time": 6000})
    gate = asyncio.Event()
    radio.on_answer = gate.wait
    pressing = hass.async_create_task(press(hass))
    await radio.moved.wait()
    if how == "release":
        up = hass.async_create_task(switch(hass, "turn_off"))
    else:
        up = hass.async_create_task(
            hass.services.async_call("button", "press", {"entity_id": RETURN}, blocking=True)
        )
    await asyncio.sleep(0.02)
    gate.set()
    await asyncio.gather(pressing, up)
    assert [m[0] for m in radio.moves] == [3, 2 if how == "release" else 9]


@pytest.mark.parametrize("what", ["hold", "battery"])
async def test_c_no_new_link_once_unloaded(hass, radio, monkeypatch, what) -> None:  # noqa: F811
    """Dead kept link, entry unloaded during the first try: no second connection."""
    monkeypatch.setattr("custom_components.gl_fingerbot.KEEP_LET_GO", 0.05)
    entry = await setup_kept(hass, radio, {**KEEP, "angle": 90})
    sent, fail = asyncio.Event(), asyncio.Event()

    async def dead(*args, **kwargs):
        sent.set()
        await fail.wait()
        raise BleakError("dead")

    monkeypatch.setattr(radio.links[0], "read_gatt_char", dead)
    bot = entry.runtime_data
    job = asyncio.create_task(bot.async_hold() if what == "hold" else bot.async_refresh())
    await sent.wait()
    assert await hass.config_entries.async_unload(entry.entry_id)
    fail.set()
    await asyncio.gather(job, return_exceptions=True)
    assert len(radio.tries) == 1
