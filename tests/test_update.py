"""Tests for the update entity and the version coordinator."""

from __future__ import annotations

from datetime import timedelta
import json
import time
from unittest.mock import AsyncMock, patch

from homeassistant.components.update import (
    ATTR_DISPLAY_PRECISION,
    ATTR_IN_PROGRESS,
    ATTR_INSTALLED_VERSION,
    ATTR_LATEST_VERSION,
    ATTR_UPDATE_PERCENTAGE,
    ATTR_VERSION,
    DOMAIN as UPDATE_DOMAIN,
    SERVICE_INSTALL,
)
from homeassistant.const import ATTR_ENTITY_ID, STATE_OFF, STATE_ON
from homeassistant.core import Event, HomeAssistant, State, callback
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import (
    area_registry as ar,
    device_registry as dr,
    entity_registry as er,
)
from homeassistant.util import dt as dt_util
import pytest
from pytest_homeassistant.common import (
    MockConfigEntry,
    async_fire_time_changed,
    mock_restore_cache_with_extra_data,
)

from custom_components.pvvx_ota.const import (
    CONF_ADDRESS,
    CONF_BETA,
    CONF_HW_ID,
    CONF_LAST_POLL,
    CONF_VERSION,
    DOMAIN,
    FIRMWARE_INDEX_URL,
    RAW_BASE_URL,
    STARTUP_POLL_DELAY,
    STARTUP_POLL_JITTER,
    VERSION_POLL_INTERVAL,
)
from custom_components.pvvx_ota.protocol import block_count, ota_end_packet

from .common import (
    ADDRESS,
    FakeClient,
    make_image,
    register_bthome_device,
    service_info,
)

ENTITY_ID = "update.lywsd03mmc_b1_6_atc_0bf8e1_firmware"
ENTITY_ID_IN_KITCHEN = "update.kitchen_lywsd03mmc_b1_6_atc_0bf8e1_firmware"
INDEX = {
    "version": 0x59,
    "betaver": 0x60,
    "custom": ["bin/ATC_v59.bin", "bin/MHO_C401_v59.bin", "?", "?", "bin/ATC_v59.bin"],
    "betafw": ["?", "?", "?", "?", "bin/ATC_v60.bin"],
}
IMAGE = make_image()


@pytest.fixture(autouse=True)
def _bluetooth(mock_bluetooth):
    """Bluetooth is mocked for every test."""


@pytest.fixture
def index_http(aioclient_mock):
    aioclient_mock.get(FIRMWARE_INDEX_URL, text=json.dumps(INDEX))
    aioclient_mock.get(RAW_BASE_URL + "bin/ATC_v59.bin", content=IMAGE)
    aioclient_mock.get(RAW_BASE_URL + "bin/ATC_v60.bin", content=IMAGE)
    return aioclient_mock


@pytest.fixture
def connect():
    """Fail the test if anything connects, unless a client is configured."""
    with (
        patch(
            "custom_components.pvvx_ota.device.establish_connection",
            AsyncMock(side_effect=AssertionError("unexpected connection")),
        ) as mock,
        patch(
            "custom_components.pvvx_ota.update.async_ble_device_from_address",
            return_value=service_info().device,
        ),
    ):
        yield mock


def _entry(hass: HomeAssistant, version=0x58, hw_id=4, options=None) -> MockConfigEntry:
    entry = MockConfigEntry(
        domain=DOMAIN,
        title="LYWSD03MMC B1.6 ATC_0BF8E1",
        unique_id=ADDRESS,
        data={
            CONF_ADDRESS: ADDRESS,
            CONF_VERSION: version,
            CONF_HW_ID: hw_id,
            CONF_LAST_POLL: time.time(),
        },
        options=options or {},
    )
    entry.add_to_hass(hass)
    return entry


async def _setup(hass: HomeAssistant, entry: MockConfigEntry) -> None:
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()


async def test_update_available(hass: HomeAssistant, index_http, connect) -> None:
    await _setup(hass, _entry(hass))
    state = hass.states.get(ENTITY_ID)
    assert state.state == STATE_ON
    assert state.attributes[ATTR_INSTALLED_VERSION] == "5.8"
    assert state.attributes[ATTR_LATEST_VERSION] == "5.9"
    # Progress is shown with one decimal in the frontend.
    assert state.attributes[ATTR_DISPLAY_PRECISION] == 1
    connect.assert_not_called()


async def test_suggests_sensor_area(hass: HomeAssistant, index_http, connect) -> None:
    source = register_bthome_device(hass, name_by_user="Living room", area="Kitchen")
    await _setup(hass, _entry(hass))

    entity = er.async_get(hass).async_get(ENTITY_ID_IN_KITCHEN)
    own = dr.async_get(hass).async_get(entity.device_id)
    assert own.id != source.id
    assert own.name == "LYWSD03MMC B1.6 ATC_0BF8E1"
    assert own.area_id == ar.async_get(hass).async_get_area_by_name("Kitchen").id
    # The sensor device itself is left alone.
    source = dr.async_get(hass).async_get(source.id)
    assert source.name == "ATC_0BF8E1"
    assert source.name_by_user == "Living room"


async def test_restore_without_connecting(
    hass: HomeAssistant, index_http, connect
) -> None:
    mock_restore_cache_with_extra_data(
        hass,
        [
            (
                State(ENTITY_ID, STATE_OFF),
                {"version": 0x59, "hw_id": 4, "last_poll": time.time()},
            )
        ],
    )
    await _setup(hass, _entry(hass, version=0x50))
    state = hass.states.get(ENTITY_ID)
    assert state.state == STATE_OFF
    assert state.attributes[ATTR_INSTALLED_VERSION] == "5.9"
    connect.assert_not_called()


async def test_beta_channel(hass: HomeAssistant, index_http, connect) -> None:
    await _setup(hass, _entry(hass, version=0x59, options={CONF_BETA: True}))
    assert hass.states.get(ENTITY_ID).attributes[ATTR_LATEST_VERSION] == "6.0"


async def test_unsupported_hardware(hass: HomeAssistant, index_http, connect) -> None:
    await _setup(hass, _entry(hass, hw_id=2))
    state = hass.states.get("update.lywsd03mmc_b1_6_atc_0bf8e1_firmware")
    assert state.state == STATE_OFF
    assert state.attributes[ATTR_LATEST_VERSION] == "5.8"


async def test_install(hass: HomeAssistant, index_http, connect) -> None:
    await _setup(hass, _entry(hass))
    client = FakeClient(
        cfg_reply=bytes([0x55, 0x58, 0, 0, 0, 0, 10, 4, 0x8B, 0, 55, 4]),
        fail_on_end=True,
    )
    connect.side_effect = None
    connect.return_value = client
    percentages: list[float] = []

    @callback
    def _on_state(event: Event) -> None:
        if (new := event.data["new_state"]) is not None and (
            pct := new.attributes.get(ATTR_UPDATE_PERCENTAGE)
        ) is not None:
            percentages.append(pct)

    unsub = hass.bus.async_listen("state_changed", _on_state)
    await hass.services.async_call(
        UPDATE_DOMAIN, SERVICE_INSTALL, {ATTR_ENTITY_ID: ENTITY_ID}, blocking=True
    )
    unsub()
    total = block_count(IMAGE)
    # Progress is reported with one decimal (129 blocks, status every 8).
    assert percentages[:3] == [0.0, 6.2, 12.4]
    assert percentages[-1] == 100
    assert percentages == sorted(percentages)
    assert client.ota_writes[-1][0] == ota_end_packet(total)
    assert len(client.ota_writes) == total + 3
    state = hass.states.get(ENTITY_ID)
    assert state.state == STATE_OFF
    assert state.attributes[ATTR_INSTALLED_VERSION] == "5.9"
    assert state.attributes[ATTR_IN_PROGRESS] is False

    entry = hass.config_entries.async_entries(DOMAIN)[0]
    assert entry.runtime_data.coordinator.state.force_poll is False
    # a poll is requested once the device had time to reboot
    async_fire_time_changed(hass, dt_util.utcnow() + timedelta(seconds=31))
    await hass.async_block_till_done()
    assert entry.runtime_data.coordinator.state.force_poll is True


async def test_reflash_same_version(hass: HomeAssistant, index_http, connect) -> None:
    await _setup(hass, _entry(hass, version=0x59))
    assert hass.states.get(ENTITY_ID).state == STATE_OFF
    client = FakeClient(
        cfg_reply=bytes([0x55, 0x59, 0, 0, 0, 0, 10, 4, 0x8B, 0, 55, 4]),
        fail_on_end=True,
    )
    connect.side_effect = None
    connect.return_value = client
    await hass.services.async_call(
        UPDATE_DOMAIN,
        SERVICE_INSTALL,
        {ATTR_ENTITY_ID: ENTITY_ID, ATTR_VERSION: "5.9"},
        blocking=True,
    )
    assert client.ota_writes[-1][0] == ota_end_packet(block_count(IMAGE))
    assert hass.states.get(ENTITY_ID).attributes[ATTR_INSTALLED_VERSION] == "5.9"


async def test_install_other_version_refused(
    hass: HomeAssistant, index_http, connect
) -> None:
    await _setup(hass, _entry(hass))
    with pytest.raises(HomeAssistantError, match=r"Only version 5\.9"):
        await hass.services.async_call(
            UPDATE_DOMAIN,
            SERVICE_INSTALL,
            {ATTR_ENTITY_ID: ENTITY_ID, ATTR_VERSION: "5.7"},
            blocking=True,
        )
    connect.assert_not_called()


async def test_install_ota_error(hass: HomeAssistant, index_http, connect) -> None:
    await _setup(hass, _entry(hass))
    connect.side_effect = None
    connect.return_value = FakeClient(
        cfg_reply=bytes([0x55, 0x58, 0, 0, 0, 0, 10, 4, 0x8B, 0, 55, 4]), status=2
    )
    with pytest.raises(HomeAssistantError, match="CRC error"):
        await hass.services.async_call(
            UPDATE_DOMAIN, SERVICE_INSTALL, {ATTR_ENTITY_ID: ENTITY_ID}, blocking=True
        )
    state = hass.states.get(ENTITY_ID)
    assert state.attributes[ATTR_INSTALLED_VERSION] == "5.8"
    assert state.attributes[ATTR_IN_PROGRESS] is False


async def test_install_out_of_range(hass: HomeAssistant, index_http, connect) -> None:
    await _setup(hass, _entry(hass))
    with (
        patch(
            "custom_components.pvvx_ota.update.async_ble_device_from_address",
            return_value=None,
        ),
        pytest.raises(HomeAssistantError, match="not in range"),
    ):
        await hass.services.async_call(
            UPDATE_DOMAIN, SERVICE_INSTALL, {ATTR_ENTITY_ID: ENTITY_ID}, blocking=True
        )


async def test_needs_poll(hass: HomeAssistant, index_http, connect) -> None:
    entry = _entry(hass)
    await _setup(hass, entry)
    coordinator = entry.runtime_data.coordinator
    info = service_info()
    assert coordinator.state.restored
    # nothing connects until the startup delay has passed
    coordinator.state.last_poll = None
    assert not coordinator._needs_poll(info, None)
    coordinator.polling_enabled = True
    assert coordinator._needs_poll(info, None)
    coordinator.state.last_poll = time.time()
    # just read by the config flow -> no poll
    assert not coordinator._needs_poll(info, None)
    coordinator.state.last_poll = (
        time.time() - VERSION_POLL_INTERVAL.total_seconds() - 1
    )
    assert coordinator._needs_poll(info, None)
    coordinator.state.last_poll = time.time()
    coordinator.request_poll()
    assert coordinator._needs_poll(info, None)
    # back-off after an attempt
    coordinator._last_attempt = time.monotonic()
    assert not coordinator._needs_poll(info, None)
    coordinator.state.restored = False
    coordinator._last_attempt = None
    assert not coordinator._needs_poll(info, None)


async def test_poll_updates_version(hass: HomeAssistant, index_http, connect) -> None:
    entry = _entry(hass)
    await _setup(hass, entry)
    coordinator = entry.runtime_data.coordinator
    with patch(
        "custom_components.pvvx_ota.coordinator.async_ble_device_from_address",
        return_value=service_info().device,
    ):
        connect.side_effect = None
        connect.return_value = FakeClient()
        await coordinator._poll(service_info())
    assert coordinator.state.version == 0x59
    coordinator.async_update_listeners()
    await hass.async_block_till_done()
    assert hass.states.get(ENTITY_ID).attributes[ATTR_INSTALLED_VERSION] == "5.9"


async def _release_notes(hass: HomeAssistant, hass_ws_client) -> dict:
    client = await hass_ws_client(hass)
    await client.send_json_auto_id(
        {"type": "update/release_notes", "entity_id": ENTITY_ID}
    )
    result = await client.receive_json()
    assert result["success"], result
    return result["result"]


async def test_release_notes_messages(
    hass: HomeAssistant, index_http, connect, hass_ws_client
) -> None:
    await _setup(hass, _entry(hass))
    result = await _release_notes(hass, hass_ws_client)
    assert "5.9" in result["release_notes"]
    assert "bin/ATC_v59.bin" in result["release_notes"]
    messages = result["messages"]
    assert [m["severity"] for m in messages] == ["warning", "warning", "info", "info"]
    assert messages[0]["message"].startswith("Do not restart")
    assert "above 40 %" in messages[1]["message"]
    assert "ESPHome Bluetooth proxy" in messages[2]["message"]
    assert "settings" in messages[3]["message"]


async def test_release_notes_messages_beta(
    hass: HomeAssistant, index_http, connect, hass_ws_client
) -> None:
    await _setup(hass, _entry(hass, version=0x59, options={CONF_BETA: True}))
    messages = (await _release_notes(hass, hass_ws_client))["messages"]
    assert len(messages) == 5
    assert messages[0]["severity"] == "warning"
    assert "beta firmware" in messages[0]["message"]


async def test_polling_starts_after_delay(
    hass: HomeAssistant, index_http, connect
) -> None:
    entry = _entry(hass)
    await _setup(hass, entry)
    coordinator = entry.runtime_data.coordinator
    coordinator.state.last_poll = None  # a poll would be due
    assert not coordinator.polling_enabled

    with patch(
        "custom_components.pvvx_ota.coordinator.async_ble_device_from_address",
        return_value=service_info().device,
    ):
        connect.side_effect = None
        connect.return_value = FakeClient()
        # an advertisement right after startup does not connect
        inject = coordinator._async_handle_bluetooth_event
        from homeassistant.components.bluetooth import BluetoothChange

        inject(service_info(), BluetoothChange.ADVERTISEMENT)
        await hass.async_block_till_done()
        connect.assert_not_called()

        async_fire_time_changed(
            hass,
            dt_util.utcnow()
            + STARTUP_POLL_DELAY
            + STARTUP_POLL_JITTER
            + timedelta(seconds=1),
        )
        await hass.async_block_till_done()
        assert coordinator.polling_enabled

        inject(service_info(), BluetoothChange.ADVERTISEMENT)
        await hass.async_block_till_done(wait_background_tasks=True)
        connect.assert_called_once()
    assert coordinator.state.version == 0x59
