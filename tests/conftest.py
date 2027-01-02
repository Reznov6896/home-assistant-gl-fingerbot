"""Fixtures: Home Assistant with its Bluetooth stack mocked, and a fake Fingerbot."""

import asyncio
import struct
import time
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import pytest
from pytest_homeassistant.common import MockConfigEntry
from pytest_homeassistant.components.bluetooth import (
    generate_advertisement_data,
    generate_ble_device,
    inject_bluetooth_service_info_bleak,
)

from custom_components.gl_fingerbot import DOMAIN
from homeassistant.components.bluetooth import SOURCE_LOCAL, BluetoothServiceInfoBleak
from homeassistant.const import CONF_ADDRESS
from homeassistant.core import HomeAssistant

ADDRESS = "AA:BB:CC:DD:EE:FF"  # not a real Fingerbot
NAME = "Test bot"
PRESS = "button.test_bot_press"
RETURN = "button.test_bot_bring_the_finger_back"
HOLD = "switch.test_bot_hold_down"
BATTERY = "sensor.test_bot_battery"
LAST_PRESS = "sensor.test_bot_last_press"
LAST_RESULT = "sensor.test_bot_last_press_result"
SIGNAL = "sensor.test_bot_bluetooth_signal"


class FakeClient:
    """Stands in for the BleakClient: records writes, answers reads."""

    def __init__(self) -> None:
        self.writes: list[bytes] = []
        self.write_times: list[float] = []
        self.battery = 87
        self.last_measure = 0  # what a read gives until the battery is measured again
        self.kept = (800, 500, 803)  # push, hold, pull
        self.measured_at: list[float] = []
        self.write_error: Exception | None = None
        self.fail_from = 0  # how many writes go through before write_error
        self.read_error: Exception | None = None
        self.gate: asyncio.Event | None = None
        self.writing = asyncio.Event()
        self.disconnected = False

    async def write_gatt_char(self, char, data, response=True) -> None:
        if data == b"\x0a":
            self.last_measure = self.battery
            self.measured_at.append(time.monotonic())
            return
        self.writing.set()
        if self.gate is not None:
            await self.gate.wait()
        if self.write_error is not None and len(self.writes) >= self.fail_from:
            raise self.write_error
        self.writes.append(bytes(data))
        if data[0] == 0x03:
            self.kept = struct.unpack("<3H", data[2:])
        self.write_times.append(time.monotonic())

    async def read_gatt_char(self, char) -> bytes:
        if self.read_error is not None:
            raise self.read_error
        return struct.pack("<6H", self.last_measure, *self.kept, 0, 0)

    async def disconnect(self) -> None:
        self.disconnected = True


def service_info(
    address: str = ADDRESS, name: str = "FGB-01", rssi: int = -70, age: float = 0
) -> BluetoothServiceInfoBleak:
    """An advertisement as the Fingerbot sends it (firmware 1.1.0), `age` seconds old."""
    manufacturer_data = {0xFFFF: bytes([1, 1, 0])}
    return BluetoothServiceInfoBleak(
        name=name,
        address=address,
        rssi=rssi,
        manufacturer_data=manufacturer_data,
        service_data={},
        service_uuids=[],
        source=SOURCE_LOCAL,
        device=generate_ble_device(address, name),
        advertisement=generate_advertisement_data(
            local_name=name, rssi=rssi, manufacturer_data=manufacturer_data
        ),
        connectable=True,
        time=time.monotonic() - age,
        tx_power=None,
    )


def advertise(hass: HomeAssistant, **kwargs) -> None:
    inject_bluetooth_service_info_bleak(hass, service_info(**kwargs))


@pytest.fixture(autouse=True)
def bluetooth_on(enable_bluetooth: None):
    """Home Assistant's Bluetooth integration, with a mocked adapter.

    Discovery flows are not started by the adverts: manufacturer id 0xFFFF also
    matches core integrations (Kegtron) whose libraries aren't installed here.
    Discovery is tested by starting the flow directly.
    """
    with patch("homeassistant.components.bluetooth.manager.discovery_flow.async_create_flow"):
        yield


@pytest.fixture(autouse=True)
def close_stale():
    """No D-Bus here."""
    with patch(
        "custom_components.gl_fingerbot.close_stale_connections_by_address",
        AsyncMock(),
        create=True,
    ) as close:
        yield close


@pytest.fixture(autouse=True)
def no_battery_delay():
    with patch("custom_components.gl_fingerbot.BATTERY_DELAY", 0, create=True):
        yield


@pytest.fixture
def client() -> FakeClient:
    return FakeClient()


@pytest.fixture
def ble(client: FakeClient):
    """Every connection returns the fake client (no real Bluetooth)."""
    with patch(
        "custom_components.gl_fingerbot.establish_connection",
        AsyncMock(return_value=client),
    ) as connect:
        yield SimpleNamespace(connect=connect)


async def setup_bot(
    hass: HomeAssistant, options: dict | None = None, in_range: bool = True
) -> MockConfigEntry:
    """Set up a bot, then let it advertise so the first battery read runs."""
    if in_range:
        # What Home Assistant remembers from before a restart.
        advertise(hass, age=30)
    entry = MockConfigEntry(
        domain=DOMAIN,
        title=NAME,
        data={CONF_ADDRESS: ADDRESS},
        unique_id=ADDRESS,
        options=options or {},
    )
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    if in_range:
        advertise(hass)
        await hass.async_block_till_done(wait_background_tasks=True)
    return entry
