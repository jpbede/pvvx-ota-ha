"""Tests for the pure protocol helpers."""

from __future__ import annotations

import pytest

from custom_components.pvvx_ota.protocol import (
    InvalidFirmware,
    block_count,
    crc16_modbus,
    format_version,
    ota_blocks,
    ota_end_packet,
    parse_config,
    validate_image,
)

from .common import CFG_REPLY, make_image


def test_crc16_modbus_check_value() -> None:
    assert crc16_modbus(b"123456789") == 0x4B37


def test_packets_layout() -> None:
    blocks = list(ota_blocks(b"\x01" * 20))
    assert len(blocks) == 2 == block_count(b"\x01" * 20)
    idx, packet = blocks[1]
    assert idx == 1
    assert len(packet) == 20
    assert packet[:2] == b"\x01\x00"
    assert packet[2:18] == b"\x01" * 4 + b"\xff" * 12
    assert int.from_bytes(packet[18:], "little") == crc16_modbus(packet[:18])
    assert ota_end_packet(2) == bytes.fromhex("02ff0100feff")


def test_parse_config() -> None:
    assert parse_config(CFG_REPLY) == (0x59, 4)
    assert parse_config(bytes([0x55, 0x59, 0, 0, 0, 0, 10, 4, 0x8B, 0, 55, 0])) == (
        0x59,
        0,
    )
    # old firmware with extended hardware id
    assert parse_config(bytes([0x55, 0x40] + [0] * 8 + [0x83, 0x0F])) == (0x40, 16 + 3)
    # very old firmware masks the hardware byte
    assert parse_config(bytes([0x55, 0x30] + [0] * 9 + [0xF2])) == (0x30, 2)
    assert parse_config(bytes([0x55, 0x59] + [0] * 8)) == (0x59, None)
    assert parse_config(b"\x55\x59") == (None, None)
    assert parse_config(bytes([0x33] + [0] * 11)) == (None, None)


def test_format_version() -> None:
    assert format_version(0x59) == "5.9"
    assert format_version(0x60) == "6.0"
    assert format_version(None) is None


def test_validate_image_ok() -> None:
    validate_image(make_image())


@pytest.mark.parametrize(
    ("mutate", "message"),
    [
        (lambda d: d[:1000], "too small"),
        (lambda d: d + b"\xff" * 0x20000, "Ext.OTA"),
        (lambda d: d[:8] + b"XXXX" + d[12:], "KNLT"),
        (lambda d: d[:0x18] + (2048).to_bytes(4, "little") + d[0x1C:], "size field"),
        (lambda d: d[:100] + b"\x00" + d[101:], "CRC"),
    ],
)
def test_validate_image_rejects(mutate, message) -> None:
    with pytest.raises(InvalidFirmware, match=message):
        validate_image(mutate(make_image()))
