"""GL.iNet Fingerbot (FGB-01) over plain Bluetooth, without the GL.iNet KVM."""

import asyncio
from datetime import timedelta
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
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers.device_registry import CONNECTION_BLUETOOTH, DeviceInfo
from homeassistant.helpers.update_coordinator import (
    DataUpdateCoordinator,
    UpdateFailedUnreachable,
)

DOMAIN = "gl_fingerbot"
# Vendor service 63630001-…: one characteristic takes commands (write) and gives
# the state (read: 6 x uint16 LE = battery %, push, hold, pull ms, repeats, interval).
CHAR_UUID = "63630002-39fe-48d0-b1d8-d18d647d5fa9"
# Press = command 0x03 (push, hold, pull in ms, uint16 LE): it stores the durations AND presses, so the angle never
# depends on what the bot kept (e.g. after a battery change). Push time sets the angle (GL: 800 ms = 90 deg,
# 1000 ms = 120 deg); 667 ms ~ 70 deg is the lowest that reached this flush intercom button. Pull = push + 3, as GL.
CMD_PRESS = bytes([0x03, 0x00]) + struct.pack("<3H", 667, 500, 670)
MANUFACTURER_ID = 0xFFFF  # advertised firmware version, 3 bytes
PLATFORMS = [Platform.BUTTON, Platform.SENSOR]

_LOGGER = logging.getLogger(__name__)

type FingerbotConfigEntry = ConfigEntry[Fingerbot]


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
        info = bluetooth.async_last_service_info(hass, self.address, connectable=True)
        version = info and info.manufacturer_data.get(MANUFACTURER_ID)
        self.device_info = DeviceInfo(
            connections={(CONNECTION_BLUETOOTH, self.address)},
            name=entry.title,
            manufacturer="GL.iNet",
            model="Fingerbot FGB-01",
            # Only when known: None would wipe the version kept in the registry.
            **({"sw_version": ".".join(map(str, version[:3]))} if version else {}),
        )

    def _error(self, key: str, err: Exception | None = None) -> HomeAssistantError:
        return HomeAssistantError(
            translation_domain=DOMAIN,
            translation_key=key,
            translation_placeholders={"name": self.name, "error": str(err)},
        )

    def _ble_device(self) -> BLEDevice | None:
        return bluetooth.async_ble_device_from_address(
            self.hass, self.address, connectable=True
        )

    async def _exchange(self, command: bytes | None) -> int | None:
        """Connect, send the command if any, then read the battery back.

        Once the command is sent, nothing raises any more: a failed read or
        disconnect must not report a press that did happen (double press).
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
                if command:
                    await client.write_gatt_char(CHAR_UUID, command, response=True)
            except BLEAK_RETRY_EXCEPTIONS as err:
                await self._disconnect(client)
                raise self._error("ble_error", err) from err
            try:
                raw = await client.read_gatt_char(CHAR_UUID)
            except BLEAK_RETRY_EXCEPTIONS as err:
                _LOGGER.warning("%s: battery read failed: %s", self.name, err)
                raw = b""
            await self._disconnect(client)
        return min(int.from_bytes(raw[:2], "little"), 100) if len(raw) >= 2 else None

    async def _disconnect(self, client: BleakClientWithServiceCache) -> None:
        try:
            await client.disconnect()
        except BLEAK_RETRY_EXCEPTIONS as err:
            _LOGGER.debug("%s: disconnect failed: %s", self.name, err)

    async def _async_update_data(self) -> int:
        try:
            battery = await self._exchange(None)
        except HomeAssistantError as err:
            battery, reason = None, str(err)
        else:
            reason = f"{self.name}: no battery reading"
        if battery is None:
            # Out of range costs no radio time, so retrying sooner is cheap.
            raise UpdateFailedUnreachable(reason, retry_after=1800)
        return battery

    async def async_press(self) -> None:
        """Press once; the reply refreshes the battery for free."""
        battery = await self._exchange(CMD_PRESS)
        if battery is not None:
            self.async_set_updated_data(battery)


async def async_setup_entry(hass: HomeAssistant, entry: FingerbotConfigEntry) -> bool:
    """Set up a Fingerbot; the first battery read runs in the background."""
    bot = Fingerbot(hass, entry)
    entry.runtime_data = bot
    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    entry.async_create_background_task(
        hass, bot.async_refresh(), f"{DOMAIN}_first_refresh_{bot.address}"
    )
    return True


async def async_unload_entry(hass: HomeAssistant, entry: FingerbotConfigEntry) -> bool:
    """Unload a Fingerbot."""
    return await hass.config_entries.async_unload_platforms(entry, PLATFORMS)
