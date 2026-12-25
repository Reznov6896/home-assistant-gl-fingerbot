"""GL.iNet Fingerbot (FGB-01) over plain Bluetooth, without the GL.iNet KVM."""

import asyncio
from collections.abc import AsyncIterator
import contextlib
from datetime import datetime, timedelta
import logging
import struct

from bleak.backends.device import BLEDevice
from bleak_retry_connector import (
    BLEAK_RETRY_EXCEPTIONS,
    BleakClientWithServiceCache,
    establish_connection,
)

from homeassistant.components import bluetooth
from homeassistant.config_entries import ConfigEntry
from homeassistant.const import CONF_ADDRESS, Platform
from homeassistant.core import HomeAssistant, callback
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers.device_registry import CONNECTION_BLUETOOTH, DeviceInfo
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator, UpdateFailedUnreachable
from homeassistant.util import dt as dt_util

DOMAIN = "gl_fingerbot"
# Vendor service 63630001-...: one characteristic takes commands (write) and gives
# the state (read: 6 x uint16 LE = battery %, push, hold, pull ms, repeats, interval).
CHAR_UUID = "63630002-39fe-48d0-b1d8-d18d647d5fa9"
# Commands, as GL.iNet's own `fingerbot` tool on the KVM sends them.
CMD_HOLD = b"\x01"  # press and stay down
CMD_RELEASE = b"\x02"  # finger back up
CMD_RETURN = b"\x09"  # bring the finger back to its rest position
CMD_BATTERY = b"\x0a"  # measure the battery: without it the bot repeats its last measure

# Options. The angle is set by the push time: the KVM uses 800 ms for its light press
# (~90 deg) and 1000 ms for its firm press (~120 deg), i.e. angle = 0.15 * ms - 30.
CONF_ANGLE = "angle"
CONF_HOLD_TIME = "hold_time"
CONF_PRESSES = "presses"
CONF_INTERVAL = "interval"
CONF_PUSH_TIME = "push_time"  # 0.1.0 stored the push time itself; still read
DEFAULT_ANGLE = 75  # written in the options of a new install
OLD_DEFAULT_ANGLE = 90  # up to 0.2.0: an install without a saved angle keeps it
DEFAULT_HOLD_TIME = 500
DEFAULT_PRESSES = 1
DEFAULT_INTERVAL = 1000
ANGLE_MIN, ANGLE_MAX = 15, 120  # 300 to 1000 ms, never above the KVM's firm press
ANGLE_LIGHT, ANGLE_FIRM = 90, 120  # the two presses the KVM offers
HOLD_TIME_MIN, HOLD_TIME_MAX = 100, 60000  # ms, the KVM's own range

MANUFACTURER_ID = 0xFFFF  # advertised firmware version, 3 bytes
GATT_TIMEOUT = 10  # seconds for a write, a read or a disconnect: a stuck link can't hold the lock
BATTERY_DELAY = 1  # seconds between asking for a measure and reading it (0.5 is enough)
PRESS_MAX_WAIT = 120  # seconds: a press or a hold that waited longer for its turn is dropped
FINGER_UP_TIME = 1  # seconds for the finger to come back from the largest angle
BATTERY_MAX_WAIT = 5  # after a longer press, don't stay connected just for the battery
PLATFORMS = [Platform.BUTTON, Platform.SENSOR, Platform.SWITCH]

RESULT_OK = "ok"
RESULT_FAILED = "failed"
RESULT_PARTIAL = "partial"  # several presses asked, only the first ones acknowledged

_LOGGER = logging.getLogger(__name__)

type FingerbotConfigEntry = ConfigEntry[Fingerbot]


class PressDropped(HomeAssistantError):
    """Not done, on purpose: the finger was brought back or the entry unloaded meanwhile."""


def angle_to_ms(angle: int) -> int:
    """Push time for an angle: 75 deg -> 700 ms, 90 -> 800, 120 -> 1000."""
    return round((angle + 30) / 0.15)


def ms_to_angle(push_ms: int) -> int:
    """Angle for a push time (reads options saved by 0.1.0)."""
    return round(0.15 * push_ms - 30)


def options_angle(options: dict) -> int:
    """Angle from the options, whichever version saved them."""
    if CONF_ANGLE in options:
        return int(options[CONF_ANGLE])
    if CONF_PUSH_TIME in options:
        return ms_to_angle(int(options[CONF_PUSH_TIME]))
    return OLD_DEFAULT_ANGLE


def press_command(options: dict, angle: int | None = None) -> bytes:
    """0x03 + push, hold, pull (ms, uint16 LE): stores the durations AND presses.

    Sent on every press, so the angle never depends on what the bot kept
    (e.g. after a battery change). Pull = push + 3 ms, as the KVM does.
    """
    push = angle_to_ms(options_angle(options) if angle is None else angle)
    hold = int(options.get(CONF_HOLD_TIME, DEFAULT_HOLD_TIME))
    return bytes([0x03, 0x00]) + struct.pack("<3H", push, hold, push + 3)


class Fingerbot(DataUpdateCoordinator[int]):
    """Battery level; connects on demand (the bot advertises every ~10.7 s)."""

    def __init__(self, hass: HomeAssistant, entry: FingerbotConfigEntry) -> None:
        super().__init__(
            hass,
            _LOGGER,
            config_entry=entry,
            name=entry.title,
            update_interval=timedelta(hours=12),
        )
        self.address: str = entry.data[CONF_ADDRESS]
        self._lock = asyncio.Lock()  # one connection at a time
        self._press_lock = asyncio.Lock()  # one movement at a time, in the order asked
        self._finger_back = 0.0  # loop time when the last press is over
        self._drop = asyncio.Event()  # set, then replaced, to drop what was asked so far
        self._hold_asked: object | None = None
        self.held = False  # assumed: the bot can't tell whether its finger is down
        self.last_press: datetime | None = None
        self.last_result: str | None = None
        self.heard = asyncio.Event()  # set by the first advertisement after setup
        info = bluetooth.async_last_service_info(hass, self.address, connectable=True)
        self.rssi: int | None = info.rssi if info else None
        version = info and info.manufacturer_data.get(MANUFACTURER_ID)
        self.device_info = DeviceInfo(
            connections={(CONNECTION_BLUETOOTH, self.address)},
            name=entry.title,
            manufacturer="GL.iNet",
            model="Fingerbot FGB-01",
            # Only when known: None would wipe the version kept in the registry.
            **({"sw_version": ".".join(map(str, version[:3]))} if version else {}),
        )

    def _error(
        self, key: str, err: Exception | None = None, **placeholders: str
    ) -> HomeAssistantError:
        return HomeAssistantError(
            translation_domain=DOMAIN,
            translation_key=key,
            translation_placeholders={
                "name": self.name,
                "error": (str(err) or type(err).__name__) if err else "",
                **placeholders,
            },
        )

    def _ble_device(self) -> BLEDevice | None:
        return bluetooth.async_ble_device_from_address(
            self.hass, self.address, connectable=True
        )

    @callback
    def async_advertisement(self, info: bluetooth.BluetoothServiceInfoBleak) -> None:
        """Every advertisement (~10.7 s apart), even unchanged: the bot is listening now.

        Keeps its signal strength. The Fingerbot always sends the same data, so a
        change-driven callback (async_register_callback) would only fire once.
        """
        self.heard.set()
        if info.rssi != self.rssi:
            self.rssi = info.rssi
            self.async_update_listeners()

    @contextlib.asynccontextmanager
    async def _connection(self) -> AsyncIterator[BleakClientWithServiceCache]:
        """Connect, and always disconnect: a bot left connected stops advertising."""
        async with self._lock:
            if (device := self._ble_device()) is None:
                raise self._error("out_of_range")
            try:
                client = await establish_connection(
                    BleakClientWithServiceCache,
                    device,
                    self.name,
                    max_attempts=3,
                    ble_device_callback=lambda: self._ble_device() or device,
                )
            except BLEAK_RETRY_EXCEPTIONS as err:
                raise self._error("ble_error", err) from err
            try:
                yield client
            finally:
                await self._disconnect(client)

    async def _write(self, client: BleakClientWithServiceCache, command: bytes) -> None:
        async with asyncio.timeout(GATT_TIMEOUT):
            await client.write_gatt_char(CHAR_UUID, command, response=True)

    async def _read(self, client: BleakClientWithServiceCache) -> tuple[int, ...]:
        """Battery %, push, hold, pull (ms)... as the bot keeps them; empty if cut short."""
        async with asyncio.timeout(GATT_TIMEOUT):
            raw = await client.read_gatt_char(CHAR_UUID)
        return struct.unpack(f"<{len(raw) // 2}H", raw[: len(raw) // 2 * 2])

    async def _read_battery(self, client: BleakClientWithServiceCache) -> int | None:
        """Have the bot measure its battery, then read it. Never raises."""
        try:
            await self._write(client, CMD_BATTERY)
            await asyncio.sleep(BATTERY_DELAY)
            state = await self._read(client)
        except Exception as err:  # a press that was done must not end in an error
            _LOGGER.warning(
                "%s: battery read failed: %s", self.name, str(err) or type(err).__name__
            )
            return None
        return min(state[0], 100) if state else None

    async def _wait_finger_back(self) -> None:
        await asyncio.sleep(max(0, self._finger_back - self.hass.loop.time()))

    async def _pause(self, delay: float, drop: asyncio.Event) -> None:
        """Wait, but give up as soon as the press is dropped."""
        with contextlib.suppress(TimeoutError):
            async with asyncio.timeout(max(0, delay)):
                await drop.wait()
        if drop.is_set():
            raise PressDropped(
                translation_domain=DOMAIN,
                translation_key="dropped",
                translation_placeholders={"name": self.name},
            )

    @contextlib.asynccontextmanager
    async def _turn(self) -> AsyncIterator[asyncio.Event]:
        """Wait for the movements asked before; raises if dropped or if it took too long."""
        drop = self._drop
        asked = self.hass.loop.time()
        async with self._press_lock:
            await self._pause(self._finger_back - self.hass.loop.time(), drop)
            if self.hass.loop.time() - asked > PRESS_MAX_WAIT:
                raise self._error("too_late")
            yield drop

    @callback
    def async_drop_presses(self) -> None:
        """Drop the presses and holds asked so far: those waiting, and the rest of a series."""
        self._drop.set()
        self._drop = asyncio.Event()

    async def _disconnect(self, client: BleakClientWithServiceCache) -> None:
        try:
            async with asyncio.timeout(GATT_TIMEOUT):
                await client.disconnect()
        except BLEAK_RETRY_EXCEPTIONS as err:
            _LOGGER.debug("%s: disconnect failed: %s", self.name, err)

    async def _async_update_data(self) -> int:
        try:
            async with self._press_lock:
                await self._wait_finger_back()  # measured at rest
                async with self._connection() as client:
                    battery = await self._read_battery(client)
        except HomeAssistantError as err:
            _LOGGER.debug("%s: battery read failed: %s", self.name, err)
            battery = None
        if battery is None:
            # HA already prefixes the name. Out of range costs no radio time, so retry sooner.
            raise UpdateFailedUnreachable("no answer over Bluetooth", retry_after=1800)
        return battery

    def _set_result(self, result: str) -> None:
        self.last_result = result
        self.async_update_listeners()

    async def async_press(self, angle: int | None = None) -> None:
        """Press (once, or as many times as set in the options, on one connection).

        Asked while another press is running, it waits for its turn (PRESS_MAX_WAIT at most).
        Once a press is acknowledged, a failed battery read or disconnect no longer
        raises: it must not report a press that did happen (double press).
        A failed write may still have pressed (lost acknowledgement): BLE can't tell.
        """
        done = 0
        battery = None
        result = RESULT_FAILED
        try:
            async with self._turn() as drop:
                options = self.config_entry.options
                command = press_command(options, angle)
                presses = int(options.get(CONF_PRESSES, DEFAULT_PRESSES))
                interval = int(options.get(CONF_INTERVAL, DEFAULT_INTERVAL)) / 1000
                movement = sum(struct.unpack("<3H", command[2:])) / 1000  # down, hold, up
                async with self._connection() as client:
                    for index in range(presses):
                        await self._pause(movement + interval if index else 0, drop)
                        try:
                            await self._write(client, command)
                        except BLEAK_RETRY_EXCEPTIONS as err:
                            if index:
                                raise self._error(
                                    "partial", err, done=str(index), presses=str(presses)
                                ) from err
                            raise self._error("ble_error", err) from err
                        finally:
                            self._finger_back = self.hass.loop.time() + movement
                        done += 1
                        self.held = False  # a press ends with the finger back up
                        self.last_press = dt_util.utcnow()
                    result = RESULT_OK
                    self._set_result(result)
                    if movement <= BATTERY_MAX_WAIT:
                        await self._wait_finger_back()
                        battery = await self._read_battery(client)
        finally:
            # Failed, dropped or cancelled (a script that was stopped): what was done still counts.
            if result != RESULT_OK:
                self._set_result(RESULT_PARTIAL if done else RESULT_FAILED)
        if battery is not None:
            self.async_set_updated_data(battery)

    async def async_hold(self) -> None:
        """Press and stay down, at the angle the bot kept (that of its last press).

        There is no command to change that angle without pressing. Refused when it is
        larger than the one set in the options, e.g. after a firm press.
        """
        self._hold_asked = asked = object()
        # Released while it was waiting: nothing to report.
        with contextlib.suppress(PressDropped):
            async with self._turn() as drop:
                if self._hold_asked is not asked:
                    return  # asked again meanwhile
                await self._hold(drop)

    async def _hold(self, drop: asyncio.Event) -> None:
        async with self._connection() as client:
            try:
                kept = await self._read(client)
                limit = angle_to_ms(options_angle(self.config_entry.options))
                if len(kept) > 1 and kept[1] > limit:
                    raise self._error(
                        "hold_angle",
                        kept=str(ms_to_angle(kept[1])),
                        angle=str(ms_to_angle(limit)),
                    )
                await self._pause(0, drop)
                await self._write(client, CMD_HOLD)
            except BLEAK_RETRY_EXCEPTIONS as err:
                raise self._error("ble_error", err) from err
            # Before the disconnect: if that one is cancelled, the finger is down anyway.
            self.held = True
            self.async_update_listeners()

    async def async_finger_up(self, command: bytes) -> None:
        """Release or return: stops a series, drops the presses waiting, then connects."""
        self.async_drop_presses()
        async with self._connection() as client:
            try:
                await self._write(client, command)
            except BLEAK_RETRY_EXCEPTIONS as err:
                raise self._error("ble_error", err) from err
            self._finger_back = self.hass.loop.time() + FINGER_UP_TIME
            # Before the disconnect, as in _hold: if that one is cancelled, the finger is up anyway.
            self.held = False
            self.async_update_listeners()


async def async_setup_entry(hass: HomeAssistant, entry: FingerbotConfigEntry) -> bool:
    """Set up a Fingerbot; the first battery read runs in the background."""
    bot = Fingerbot(hass, entry)
    entry.runtime_data = bot
    entry.async_on_unload(
        bluetooth.async_register_advertisement_callback(
            hass, bot.async_advertisement, bot.address
        )
    )
    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    entry.async_create_background_task(
        hass, _first_refresh(bot), f"{DOMAIN}_first_refresh_{bot.address}"
    )
    return True


async def _first_refresh(bot: Fingerbot) -> None:
    """Wait for one advertisement (~10.7 s apart) so a restart doesn't start with a miss.

    Not the one Home Assistant remembers from before the restart: only a new one
    says the bot is listening now.
    """
    with contextlib.suppress(TimeoutError):
        async with asyncio.timeout(60):
            await bot.heard.wait()
    await bot.async_refresh()


async def async_unload_entry(hass: HomeAssistant, entry: FingerbotConfigEntry) -> bool:
    """Unload a Fingerbot."""
    if unloaded := await hass.config_entries.async_unload_platforms(entry, PLATFORMS):
        entry.runtime_data.async_drop_presses()  # none may press once unloaded
    return unloaded
