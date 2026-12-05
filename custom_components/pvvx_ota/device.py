"""GATT operations on a pvvx thermometer (version query and Telink OTA).

All connections go through bleak-retry-connector with a BLEDevice obtained from
Home Assistant's bluetooth integration, so they work over a local adapter as
well as over ESPHome Bluetooth proxies.
"""

from __future__ import annotations

import asyncio
from collections.abc import Callable
import contextlib
from dataclasses import dataclass
import logging

from bleak import BleakClient
from bleak.backends.device import BLEDevice
from bleak.exc import BleakError
from bleak_retry_connector import BleakClientWithServiceCache, establish_connection

from .const import (
    BATTERY_CHAR_UUID,
    CFG_CHAR_UUID,
    CMD_GET_CONFIG,
    OTA_CHAR_UUID,
    OTA_ERRORS,
)
from .protocol import (
    OTA_START_0,
    OTA_START_1,
    block_count,
    ota_blocks,
    ota_end_packet,
    parse_config,
)

_LOGGER = logging.getLogger(__name__)

CONFIG_REPLY_TIMEOUT = 5.0
CONFIG_ATTEMPTS = 3
STATUS_EVERY = 8  # blocks between OTA status reads, as in the web flasher
UNPACED_DELAY = 0.02  # pacing when the OTA characteristic has no write-with-response


class PvvxError(Exception):
    """Base error for device operations."""


class NotPvvxDevice(PvvxError):
    """The device does not look like a pvvx custom firmware."""


class OtaError(PvvxError):
    """The device reported an OTA error."""


@dataclass(frozen=True, slots=True)
class PvvxInfo:
    """Information read from a device."""

    version: int
    hw_id: int | None


def _ota_error(code: int) -> str:
    return OTA_ERRORS[code] if code < len(OTA_ERRORS) else f"code {code}"


async def _connect(ble_device: BLEDevice) -> BleakClient:
    return await establish_connection(
        BleakClientWithServiceCache,
        ble_device,
        ble_device.name or ble_device.address,
        max_attempts=4,
    )


def _supports_response(client: BleakClient, uuid: str) -> bool:
    char = client.services.get_characteristic(uuid)
    if char is None:
        raise NotPvvxDevice(f"Characteristic {uuid} not found")
    return "write" in char.properties


async def _read_config(client: BleakClient) -> PvvxInfo:
    """Send command 0x55 and parse the notification reply."""
    response = _supports_response(client, CFG_CHAR_UUID)
    loop = asyncio.get_running_loop()
    reply: asyncio.Future[bytes] = loop.create_future()

    def _on_notify(_: object, data: bytearray) -> None:
        if data[:1] == bytes([CMD_GET_CONFIG]) and not reply.done():
            reply.set_result(bytes(data))

    await client.start_notify(CFG_CHAR_UUID, _on_notify)
    try:
        for _attempt in range(CONFIG_ATTEMPTS):
            await client.write_gatt_char(
                CFG_CHAR_UUID, bytes([CMD_GET_CONFIG]), response=response
            )
            try:
                data = await asyncio.wait_for(
                    asyncio.shield(reply), CONFIG_REPLY_TIMEOUT
                )
                break
            except TimeoutError:
                continue
        else:
            raise NotPvvxDevice("No reply to the config request")
    finally:
        with contextlib.suppress(BleakError):
            await client.stop_notify(CFG_CHAR_UUID)
    version, hw_id = parse_config(data)
    if version is None:
        raise NotPvvxDevice(f"Unexpected config reply {data.hex()}")
    return PvvxInfo(version, hw_id)


async def _read_battery(client: BleakClient) -> int | None:
    if client.services.get_characteristic(BATTERY_CHAR_UUID) is None:
        return None
    try:
        data = await client.read_gatt_char(BATTERY_CHAR_UUID)
    except BleakError:
        return None
    return data[0] if data else None


async def async_read_info(ble_device: BLEDevice) -> PvvxInfo:
    """Connect and read firmware version and hardware id."""
    client = await _connect(ble_device)
    try:
        if client.services.get_characteristic(OTA_CHAR_UUID) is None:
            raise NotPvvxDevice("Telink OTA characteristic not found")
        return await _read_config(client)
    finally:
        await client.disconnect()


async def async_flash(
    ble_device: BLEDevice,
    image: bytes,
    *,
    expected_hw_id: int | None,
    min_battery: int | None,
    progress: Callable[[float], None],
) -> None:
    """Flash a validated firmware image with the Telink OTA protocol."""
    client = await _connect(ble_device)
    finished = False
    try:
        info = await _read_config(client)
        if expected_hw_id is not None and info.hw_id != expected_hw_id:
            raise PvvxError(
                f"Hardware id changed ({expected_hw_id} -> {info.hw_id}), aborting"
            )
        if min_battery is not None:
            battery = await _read_battery(client)
            if battery is not None and battery < min_battery:
                raise PvvxError(
                    f"Battery at {battery} %, at least {min_battery} % is needed"
                )

        response = _supports_response(client, OTA_CHAR_UUID)
        await client.write_gatt_char(OTA_CHAR_UUID, OTA_START_0, response=response)
        await client.write_gatt_char(OTA_CHAR_UUID, OTA_START_1, response=response)
        await asyncio.sleep(0.3)

        total = block_count(image)
        for index, packet in ota_blocks(image):
            await client.write_gatt_char(OTA_CHAR_UUID, packet, response=response)
            if not response:
                await asyncio.sleep(UNPACED_DELAY)
            if (index + 1) % STATUS_EVERY == 0:
                status = await client.read_gatt_char(OTA_CHAR_UUID)
                if status and status[0]:
                    raise OtaError(
                        f"OTA error at block {index}: {_ota_error(status[0])}"
                    )
                progress(100 * (index + 1) / total)

        if not response:
            # A read returns only after all queued writes went out.
            status = await client.read_gatt_char(OTA_CHAR_UUID)
            if status and status[0]:
                raise OtaError(f"OTA error before end: {_ota_error(status[0])}")

        finished = True
        # The device checks the CRC and reboots at once; it never answers this.
        try:
            await client.write_gatt_char(
                OTA_CHAR_UUID, ota_end_packet(total), response=False
            )
        except BleakError as err:
            _LOGGER.debug("Expected error after OTA end marker: %s", err)
        progress(100)
    finally:
        try:
            await client.disconnect()
        except BleakError as err:
            _LOGGER.debug("Disconnect failed (finished=%s): %s", finished, err)
