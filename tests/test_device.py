"""Tests for GATT operations with a fake Bleak client."""

from __future__ import annotations

from unittest.mock import AsyncMock, patch

from bleak.backends.device import BLEDevice
import pytest

from custom_components.pvvx_ota.device import (
    NotPvvxDevice,
    OtaError,
    PvvxError,
    async_flash,
    async_read_info,
)
from custom_components.pvvx_ota.protocol import block_count, ota_end_packet

from .common import ADDRESS, FakeClient, make_image

DEVICE = BLEDevice(ADDRESS, "ATC_0BF8E1", None)


def _patch_connect(client: FakeClient):
    return patch(
        "custom_components.pvvx_ota.device.establish_connection",
        AsyncMock(return_value=client),
    )


async def test_read_info() -> None:
    client = FakeClient()
    with _patch_connect(client):
        info = await async_read_info(DEVICE)
    assert (info.version, info.hw_id) == (0x59, 4)
    assert client.disconnected


async def test_read_info_without_ota_service() -> None:
    with _patch_connect(FakeClient(ota=False)), pytest.raises(NotPvvxDevice):
        await async_read_info(DEVICE)


async def test_read_info_no_reply(monkeypatch) -> None:
    monkeypatch.setattr("custom_components.pvvx_ota.device.CONFIG_REPLY_TIMEOUT", 0.01)
    with _patch_connect(FakeClient(cfg_reply=None)), pytest.raises(NotPvvxDevice):
        await async_read_info(DEVICE)


async def test_flash_sequence() -> None:
    image = make_image()
    total = block_count(image)
    client = FakeClient(fail_on_end=True)
    progress: list[float] = []
    with _patch_connect(client):
        await async_flash(
            DEVICE, image, expected_hw_id=4, min_battery=40, progress=progress.append
        )
    writes = [w for w, _ in client.ota_writes]
    assert writes[0] == bytes.fromhex("00ff")
    assert writes[1] == bytes.fromhex("01ff")
    assert len(writes) == total + 3
    assert writes[2][:2] == b"\x00\x00"
    assert writes[-1] == ota_end_packet(total)
    # blocks with response, end marker without
    assert all(resp for _, resp in client.ota_writes[:-1])
    assert client.ota_writes[-1][1] is False
    assert client.status_reads == total // 8
    assert progress[-1] == 100
    assert client.disconnected


async def test_flash_reports_ota_error() -> None:
    with (
        _patch_connect(FakeClient(status=2)),
        pytest.raises(OtaError, match="CRC error"),
    ):
        await async_flash(
            DEVICE,
            make_image(),
            expected_hw_id=4,
            min_battery=None,
            progress=lambda _: None,
        )


async def test_flash_refuses_other_hardware() -> None:
    client = FakeClient()
    with _patch_connect(client), pytest.raises(PvvxError, match="Hardware id"):
        await async_flash(
            DEVICE,
            make_image(),
            expected_hw_id=0,
            min_battery=None,
            progress=lambda _: None,
        )
    assert client.ota_writes == []


async def test_flash_refuses_low_battery() -> None:
    client = FakeClient(battery=20)
    with _patch_connect(client), pytest.raises(PvvxError, match="Battery"):
        await async_flash(
            DEVICE,
            make_image(),
            expected_hw_id=4,
            min_battery=40,
            progress=lambda _: None,
        )
    assert client.ota_writes == []
