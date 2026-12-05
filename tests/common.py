"""Shared test helpers."""

from __future__ import annotations

import struct
import zlib

from bleak.exc import BleakError

from custom_components.pvvx_ota.const import (
    BATTERY_CHAR_UUID,
    CFG_CHAR_UUID,
    OTA_CHAR_UUID,
)

ADDRESS = "A4:C1:38:0B:F8:E1"
# 0x55 reply: version 5.9, hardware id 4 (LYWSD03MMC B1.6)
CFG_REPLY = bytes([0x55, 0x59, 0, 0, 0, 0, 10, 4, 0x8B, 0, 55, 4])


def make_image(size: int = 2052, fill: int = 0xA5) -> bytes:
    """Build a minimal image that passes validate_image (size % 16 == 4)."""
    data = bytearray([fill]) * size
    data[8:12] = b"KNLT"
    struct.pack_into("<I", data, 0x18, size)
    struct.pack_into("<I", data, size - 4, (~zlib.crc32(data[: size - 4])) & 0xFFFFFFFF)
    return bytes(data)


class FakeChar:
    """A GATT characteristic stub."""

    def __init__(self, properties: list[str]) -> None:
        self.properties = properties


class FakeServices:
    """Service collection stub."""

    def __init__(self, chars: dict[str, FakeChar]) -> None:
        self._chars = chars

    def get_characteristic(self, uuid: str) -> FakeChar | None:
        return self._chars.get(uuid)


class FakeClient:
    """Records GATT traffic of a pvvx device."""

    def __init__(
        self,
        *,
        cfg_reply: bytes | None = CFG_REPLY,
        ota: bool = True,
        battery: int | None = 90,
        status: int = 0,
        fail_on_end: bool = False,
    ) -> None:
        chars = {CFG_CHAR_UUID: FakeChar(["read", "write", "notify"])}
        if ota:
            chars[OTA_CHAR_UUID] = FakeChar(["read", "write", "write-without-response"])
        if battery is not None:
            chars[BATTERY_CHAR_UUID] = FakeChar(["read"])
        self.services = FakeServices(chars)
        self.cfg_reply = cfg_reply
        self.battery = battery
        self.status = status
        self.fail_on_end = fail_on_end
        self.ota_writes: list[tuple[bytes, bool]] = []
        self.status_reads = 0
        self.disconnected = False
        self._notify = None

    async def start_notify(self, uuid, callback) -> None:
        self._notify = callback

    async def stop_notify(self, uuid) -> None:
        self._notify = None

    async def write_gatt_char(self, uuid, data, response=False) -> None:
        data = bytes(data)
        if uuid == CFG_CHAR_UUID:
            if data == b"\x55" and self.cfg_reply is not None and self._notify:
                self._notify(None, bytearray(self.cfg_reply))
            return
        if uuid == OTA_CHAR_UUID:
            if data[:2] == b"\x02\xff" and len(data) == 6 and self.fail_on_end:
                self.ota_writes.append((data, response))
                raise BleakError("disconnected")
            self.ota_writes.append((data, response))

    async def read_gatt_char(self, uuid) -> bytearray:
        if uuid == OTA_CHAR_UUID:
            self.status_reads += 1
            return bytearray([self.status])
        if uuid == BATTERY_CHAR_UUID:
            return bytearray([self.battery])
        raise BleakError("unexpected read")

    async def disconnect(self) -> None:
        self.disconnected = True


def service_info(name: str = "ATC_0BF8E1", address: str = ADDRESS):
    """Build a BluetoothServiceInfoBleak for a pvvx device."""
    from bleak.backends.device import BLEDevice
    from homeassistant.components.bluetooth import BluetoothServiceInfoBleak

    return BluetoothServiceInfoBleak(
        name=name,
        address=address,
        rssi=-60,
        manufacturer_data={},
        service_data={"0000fcd2-0000-1000-8000-00805f9b34fb": b"\x40\x00"},
        service_uuids=[],
        source="local",
        device=BLEDevice(address, name, None),
        advertisement=None,
        connectable=True,
        time=0,
        tx_power=None,
    )


def register_bthome_device(
    hass, name: str = "ATC_0BF8E1", name_by_user: str | None = None, area=None
):
    """Register the device BTHome would create for ADDRESS."""
    from homeassistant.helpers import area_registry as ar, device_registry as dr
    from pytest_homeassistant.common import MockConfigEntry

    bthome = MockConfigEntry(domain="bthome", unique_id=ADDRESS)
    bthome.add_to_hass(hass)
    registry = dr.async_get(hass)
    device = registry.async_get_or_create(
        config_entry_id=bthome.entry_id,
        connections={(dr.CONNECTION_BLUETOOTH, ADDRESS)},
        identifiers={("bthome", ADDRESS)},
        name=name,
    )
    area_id = ar.async_get(hass).async_create(area).id if area else None
    return registry.async_update_device(
        device.id, name_by_user=name_by_user, area_id=area_id
    )
