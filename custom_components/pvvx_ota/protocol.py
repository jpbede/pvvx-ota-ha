"""Pure helpers for the pvvx / Telink BLE OTA protocol.

Ported from TelinkMiFlasher.html and utils/ble_ota.py of
https://github.com/pvvx/ATC_MiThermometer. No Home Assistant imports here.
"""

from __future__ import annotations

from collections.abc import Iterator
import struct
import zlib

from .const import MAX_BLE_OTA_SIZE

OTA_START_0 = bytes.fromhex("00ff")
OTA_START_1 = bytes.fromhex("01ff")
TELINK_SIGNATURE = 0x544C4E4B  # "KNLT" at offset 8


class InvalidFirmware(ValueError):
    """Raised when a firmware image fails validation."""


def crc16_modbus(data: bytes) -> int:
    """CRC-16/MODBUS as used for each OTA block."""
    crc = 0xFFFF
    for byte in data:
        crc ^= byte
        for _ in range(8):
            crc = (crc >> 1) ^ 0xA001 if crc & 1 else crc >> 1
    return crc


def pad_image(image: bytes) -> bytes:
    """Pad an image with 0xFF to a multiple of 16 bytes."""
    return image + b"\xff" * (-len(image) % 16)


def block_count(image: bytes) -> int:
    """Number of 16-byte OTA blocks for an image."""
    return len(pad_image(image)) // 16


def ota_blocks(image: bytes) -> Iterator[tuple[int, bytes]]:
    """Yield (index, packet) for every data block: [idx LE16][16 bytes][crc LE16]."""
    fw = pad_image(image)
    for i in range(len(fw) // 16):
        packet = struct.pack("<H", i) + fw[i * 16 : i * 16 + 16]
        yield i, packet + struct.pack("<H", crc16_modbus(packet))


def ota_end_packet(count: int) -> bytes:
    """End marker: 02ff + last index + its complement."""
    last = count - 1
    return bytes.fromhex("02ff") + struct.pack("<HH", last, ~last & 0xFFFF)


def parse_config(reply: bytes) -> tuple[int | None, int | None]:
    """Parse the reply to command 0x55 into (firmware version, hardware id)."""
    if len(reply) < 10 or reply[0] != 0x55:
        return None, None
    ver = reply[1]
    if len(reply) < 12:
        return ver, None
    hver = reply[11] & 0x87 if ver < 0x36 else reply[11]
    if ver >= 0x48:
        return ver, hver
    hw = hver & 0x0F
    if hw == 0x0F:
        return ver, 16 + (reply[10] & 0x7F)
    return ver, hw


def format_version(ver: int | None) -> str | None:
    """Format the version byte as shown by the flasher (0x59 -> "5.9")."""
    if ver is None:
        return None
    return f"{ver >> 4}.{ver & 0x0F}"


def validate_image(image: bytes) -> None:
    """Check a Telink OTA image like testOTAFirmware() in the web flasher."""
    size = len(image)
    if size < 1024:
        raise InvalidFirmware("Image too small")
    if size > MAX_BLE_OTA_SIZE:
        raise InvalidFirmware(
            f"Image of {size} bytes needs Ext.OTA, which is not supported"
        )
    if struct.unpack_from("<I", image, 8)[0] != TELINK_SIGNATURE:
        raise InvalidFirmware("Not a Telink OTA image (missing KNLT signature)")
    hsize = struct.unpack_from("<I", image, 0x18)[0]
    if hsize > size or (hsize & 0x0F) != 4:
        raise InvalidFirmware("Invalid size field in image header")
    expected = struct.unpack_from("<I", image, hsize - 4)[0]
    # Telink uses CRC-32 without the final XOR (init 0xFFFFFFFF, reflected).
    if (~zlib.crc32(image[: hsize - 4])) & 0xFFFFFFFF != expected:
        raise InvalidFirmware("Image CRC mismatch")
