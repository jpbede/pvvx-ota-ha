"""Tests for the config flow."""

from __future__ import annotations

from unittest.mock import AsyncMock, patch

from homeassistant.config_entries import SOURCE_BLUETOOTH, SOURCE_USER
from homeassistant.core import HomeAssistant
from homeassistant.data_entry_flow import FlowResultType
import pytest
from pytest_homeassistant.common import MockConfigEntry

from custom_components.pvvx_ota.const import (
    CONF_ADDRESS,
    CONF_BETA,
    CONF_HW_ID,
    CONF_LAST_POLL,
    CONF_VERSION,
    DOMAIN,
)
from custom_components.pvvx_ota.device import NotPvvxDevice, PvvxInfo

from .common import ADDRESS, service_info

FLOW = "custom_components.pvvx_ota.config_flow"


@pytest.fixture(autouse=True)
def _bluetooth(mock_bluetooth):
    """Bluetooth is mocked for every flow test."""


@pytest.fixture
def mock_setup_entry():
    with patch(
        "custom_components.pvvx_ota.async_setup_entry", return_value=True
    ) as mock:
        yield mock


def _patch_probe(result):
    kwargs = (
        {"side_effect": result}
        if isinstance(result, Exception)
        else {"return_value": result}
    )
    return (
        patch(
            f"{FLOW}.async_ble_device_from_address", return_value=service_info().device
        ),
        patch(f"{FLOW}.async_read_info", AsyncMock(**kwargs)),
    )


async def test_bluetooth_discovery(hass: HomeAssistant, mock_setup_entry) -> None:
    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": SOURCE_BLUETOOTH}, data=service_info()
    )
    assert result["type"] is FlowResultType.FORM
    assert result["step_id"] == "bluetooth_confirm"

    p1, p2 = _patch_probe(PvvxInfo(0x59, 4))
    with p1, p2:
        result = await hass.config_entries.flow.async_configure(result["flow_id"], {})
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert result["title"] == "LYWSD03MMC B1.6 ATC_0BF8E1"
    assert result["data"][CONF_ADDRESS] == ADDRESS
    assert result["data"][CONF_VERSION] == 0x59
    assert result["data"][CONF_HW_ID] == 4
    assert result["data"][CONF_LAST_POLL] > 0
    assert result["result"].unique_id == ADDRESS


async def test_bluetooth_discovery_cannot_connect(hass: HomeAssistant) -> None:
    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": SOURCE_BLUETOOTH}, data=service_info()
    )
    with patch(f"{FLOW}.async_ble_device_from_address", return_value=None):
        result = await hass.config_entries.flow.async_configure(result["flow_id"], {})
    assert result["type"] is FlowResultType.FORM
    assert result["errors"] == {"base": "cannot_connect"}


async def test_bluetooth_discovery_not_pvvx(hass: HomeAssistant) -> None:
    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": SOURCE_BLUETOOTH}, data=service_info()
    )
    p1, p2 = _patch_probe(NotPvvxDevice("nope"))
    with p1, p2:
        result = await hass.config_entries.flow.async_configure(result["flow_id"], {})
    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "not_supported"


async def test_bluetooth_already_configured(hass: HomeAssistant) -> None:
    MockConfigEntry(
        domain=DOMAIN, unique_id=ADDRESS, data={CONF_ADDRESS: ADDRESS}
    ).add_to_hass(hass)
    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": SOURCE_BLUETOOTH}, data=service_info()
    )
    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "already_configured"


async def test_user_step(hass: HomeAssistant, mock_setup_entry) -> None:
    other = service_info("Renamed sensor", "A4:C1:38:00:00:01")
    with patch(
        f"{FLOW}.async_discovered_service_info", return_value=[other, service_info()]
    ):
        result = await hass.config_entries.flow.async_init(
            DOMAIN, context={"source": SOURCE_USER}
        )
    assert result["type"] is FlowResultType.FORM
    assert result["step_id"] == "user"

    p1, p2 = _patch_probe(PvvxInfo(0x58, 1))
    with p1, p2:
        result = await hass.config_entries.flow.async_configure(
            result["flow_id"], {CONF_ADDRESS: "A4:C1:38:00:00:01"}
        )
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert result["title"] == "MHO-C401 (old) Renamed sensor"


async def test_user_step_not_pvvx(hass: HomeAssistant) -> None:
    with patch(f"{FLOW}.async_discovered_service_info", return_value=[service_info()]):
        result = await hass.config_entries.flow.async_init(
            DOMAIN, context={"source": SOURCE_USER}
        )
    p1, p2 = _patch_probe(NotPvvxDevice("nope"))
    with p1, p2:
        result = await hass.config_entries.flow.async_configure(
            result["flow_id"], {CONF_ADDRESS: ADDRESS}
        )
    assert result["errors"] == {"base": "not_supported"}


async def test_user_step_no_devices(hass: HomeAssistant) -> None:
    with patch(f"{FLOW}.async_discovered_service_info", return_value=[]):
        result = await hass.config_entries.flow.async_init(
            DOMAIN, context={"source": SOURCE_USER}
        )
    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "no_devices_found"


async def test_options_flow(hass: HomeAssistant, mock_setup_entry) -> None:
    entry = MockConfigEntry(
        domain=DOMAIN,
        unique_id=ADDRESS,
        data={CONF_ADDRESS: ADDRESS, CONF_VERSION: 0x59, CONF_HW_ID: 4},
    )
    entry.add_to_hass(hass)
    result = await hass.config_entries.options.async_init(entry.entry_id)
    assert result["type"] is FlowResultType.FORM
    result = await hass.config_entries.options.async_configure(
        result["flow_id"], {CONF_BETA: True}
    )
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert entry.options == {CONF_BETA: True}
