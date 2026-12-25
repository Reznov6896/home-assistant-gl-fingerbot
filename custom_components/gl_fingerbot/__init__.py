"""GL.iNet Fingerbot (FGB-01) over plain Bluetooth, without the GL.iNet KVM."""

import asyncio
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

MANUFACTURER_ID = 0xFFFF  # advertised firmware version, 3 bytes
GATT_TIMEOUT = 10  # seconds for a write, a read or a disconnect: a stuck link can't hold the lock
PLATFORMS = [Platform.BUTTON, Platform.SENSOR, Platform.SWITCH]

RESULT_OK = "ok"
RESULT_FAILED = "failed"
RESULT_IGNORED = "ignored"
RESULT_PARTIAL = "partial"  # several presses asked, only the first ones acknowledged

_LOGGER = logging.getLogger(__name__)

type FingerbotConfigEntry = ConfigEntry[Fingerbot]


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


def press_command(options: dict) -> bytes:
    """0x03 + push, hold, pull (ms, uint16 LE): stores the durations AND presses.

    Sent on every press, so the angle never depends on what the bot kept
    (e.g. after a battery change). Pull = push + 3 ms, as the KVM does.
    """
    push = angle_to_ms(options_angle(options))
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
        self._lock = asyncio.Lock()
        self._pressing = False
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

    async def _exchange(
        self, commands: list[bytes], pause: float = 0, sent: list[bytes] | None = None
    ) -> int | None:
        """Connect, send the commands (pause seconds apart), then read the battery.

        Once the first write is acknowledged, a failed read or disconnect no longer
        raises: it must not report a press that did happen (double press).
        A failed write may still have pressed (lost acknowledgement): BLE can't tell.
        `sent` receives the commands as they are acknowledged.
        """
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
                for index, command in enumerate(commands):
                    if index:
                        await asyncio.sleep(pause)
                    try:
                        async with asyncio.timeout(GATT_TIMEOUT):
                            await client.write_gatt_char(CHAR_UUID, command, response=True)
                    except BLEAK_RETRY_EXCEPTIONS as err:
                        if index:
                            raise self._error(
                                "partial", err, done=str(index), presses=str(len(commands))
                            ) from err
                        raise self._error("ble_error", err) from err
                    if sent is not None:
                        sent.append(command)
                try:
                    async with asyncio.timeout(GATT_TIMEOUT):
                        raw = await client.read_gatt_char(CHAR_UUID)
                except BLEAK_RETRY_EXCEPTIONS as err:
                    _LOGGER.warning(
                        "%s: battery read failed: %s", self.name, str(err) or type(err).__name__
                    )
                    raw = b""
            finally:
                # Always, cancellation included: a bot left connected stops advertising.
                await self._disconnect(client)
        return min(int.from_bytes(raw[:2], "little"), 100) if len(raw) >= 2 else None

    async def _disconnect(self, client: BleakClientWithServiceCache) -> None:
        try:
            async with asyncio.timeout(GATT_TIMEOUT):
                await client.disconnect()
        except BLEAK_RETRY_EXCEPTIONS as err:
            _LOGGER.debug("%s: disconnect failed: %s", self.name, err)

    async def _async_update_data(self) -> int:
        try:
            battery = await self._exchange([])
        except HomeAssistantError as err:
            _LOGGER.debug("%s: battery read failed: %s", self.name, err)
            battery = None
        if battery is None:
            # HA already prefixes the name. Out of range costs no radio time, so retry sooner.
            raise UpdateFailedUnreachable("no answer over Bluetooth", retry_after=1800)
        return battery

    def _set_result(self, result: str) -> None:
        self.last_result = result
        if result in (RESULT_OK, RESULT_PARTIAL):
            self.last_press = dt_util.utcnow()
        self.async_update_listeners()

    async def async_press(self) -> None:
        """Press (once, or as many times as set in the options, on one connection).

        A second press while one is still running is ignored, so a double tap
        doesn't press twice. The reply refreshes the battery for free.
        """
        if self._pressing:
            _LOGGER.debug("%s: already pressing, second press ignored", self.name)
            self._set_result(RESULT_IGNORED)
            return
        options = self.config_entry.options
        command = press_command(options)
        presses = int(options.get(CONF_PRESSES, DEFAULT_PRESSES))
        push = angle_to_ms(options_angle(options))
        hold = int(options.get(CONF_HOLD_TIME, DEFAULT_HOLD_TIME))
        interval = int(options.get(CONF_INTERVAL, DEFAULT_INTERVAL))
        # The next press waits for the whole movement (down, hold, up) plus the pause.
        pause = (2 * push + 3 + hold + interval) / 1000
        sent: list[bytes] = []
        self._pressing = True
        try:
            battery = await self._exchange([command] * presses, pause, sent)
        except HomeAssistantError as err:
            if err.translation_key == "partial":
                self.held = False
                self._set_result(RESULT_PARTIAL)
            else:
                self._set_result(RESULT_FAILED)
            raise
        except asyncio.CancelledError:
            # The script that asked was stopped: the presses already done still count.
            if sent:
                self.held = False
                self._set_result(RESULT_OK if len(sent) == presses else RESULT_PARTIAL)
            raise
        finally:
            self._pressing = False
        self.held = False  # a press ends with the finger back up
        self._set_result(RESULT_OK)
        if battery is not None:
            self.async_set_updated_data(battery)

    async def async_send(self, command: bytes) -> None:
        """One raw command: hold, release or return. Only hold leaves the finger down."""
        battery = await self._exchange([command])
        self.held = command == CMD_HOLD
        if battery is not None:
            self.async_set_updated_data(battery)
        else:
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
    return await hass.config_entries.async_unload_platforms(entry, PLATFORMS)
