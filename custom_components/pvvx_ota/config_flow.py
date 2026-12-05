"""Config flow for the pvvx firmware update integration."""

from __future__ import annotations

import logging
import time
from typing import Any

from bleak.exc import BleakError
from bleak_retry_connector import BleakNotFoundError
from homeassistant.components.bluetooth import (
    BluetoothServiceInfoBleak,
    async_ble_device_from_address,
    async_discovered_service_info,
)
from homeassistant.config_entries import (
    ConfigEntry,
    ConfigFlow,
    ConfigFlowResult,
    OptionsFlowWithReload,
)
from homeassistant.core import callback
import probatio

from .const import (
    CONF_ADDRESS,
    CONF_BETA,
    CONF_HW_ID,
    CONF_LAST_POLL,
    CONF_VERSION,
    DOMAIN,
    hw_name,
)
from .device import NotPvvxDevice, PvvxInfo, async_read_info
from .protocol import format_version

_LOGGER = logging.getLogger(__name__)

# Default BLE names of the pvvx firmware (src/ble.c, ble_set_name()).
DEFAULT_NAME_PREFIXES = (
    "ATC_", "MHO_", "CGG_", "CGD_", "BTH_", "BTE_", "TS0_", "TH0_", "ZTH_",
    "TNK_", "SDM_", "DIY_", "PLM_", "TH3_", "ZL2_", "TH5_", "ZYP_", "ZY2_",
    "ZG2_", "TH1-", "ZBM-", "MJ6_", "ZG3_", "D02_", "ZGV_", "W21_", "MC7_",
)  # fmt: skip


class _CannotConnect(Exception):
    """No connectable path to the device."""


def _title(name: str | None, address: str, info: PvvxInfo) -> str:
    return f"{hw_name(info.hw_id)} {name or address}"


class PvvxOtaConfigFlow(ConfigFlow, domain=DOMAIN):
    """Handle a config flow for pvvx thermometers."""

    VERSION = 1

    def __init__(self) -> None:
        """Initialize the flow."""
        self._discovery_info: BluetoothServiceInfoBleak | None = None
        self._discovered: dict[str, BluetoothServiceInfoBleak] = {}

    @staticmethod
    @callback
    def async_get_options_flow(config_entry: ConfigEntry) -> PvvxOtaOptionsFlow:
        """Return the options flow."""
        return PvvxOtaOptionsFlow()

    async def _async_probe(self, address: str) -> PvvxInfo:
        ble_device = async_ble_device_from_address(self.hass, address, connectable=True)
        if ble_device is None:
            raise _CannotConnect
        try:
            return await async_read_info(ble_device)
        except (BleakError, BleakNotFoundError, TimeoutError) as err:
            _LOGGER.debug("Could not connect to %s: %s", address, err)
            raise _CannotConnect from err

    def _create(
        self, name: str | None, address: str, info: PvvxInfo
    ) -> ConfigFlowResult:
        return self.async_create_entry(
            title=_title(name, address, info),
            data={
                CONF_ADDRESS: address,
                CONF_VERSION: info.version,
                CONF_HW_ID: info.hw_id,
                CONF_LAST_POLL: time.time(),
            },
        )

    async def async_step_bluetooth(
        self, discovery_info: BluetoothServiceInfoBleak
    ) -> ConfigFlowResult:
        """Handle a device found by Bluetooth discovery."""
        await self.async_set_unique_id(discovery_info.address)
        self._abort_if_unique_id_configured()
        self._discovery_info = discovery_info
        self.context["title_placeholders"] = {
            "name": discovery_info.name or discovery_info.address
        }
        return await self.async_step_bluetooth_confirm()

    async def async_step_bluetooth_confirm(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Confirm a discovered device; connecting verifies it runs pvvx firmware."""
        assert self._discovery_info is not None
        info = self._discovery_info
        errors: dict[str, str] = {}
        if user_input is not None:
            try:
                dev = await self._async_probe(info.address)
            except _CannotConnect:
                errors["base"] = "cannot_connect"
            except NotPvvxDevice:
                return self.async_abort(reason="not_supported")
            else:
                return self._create(info.name, info.address, dev)

        self._set_confirm_only()
        return self.async_show_form(
            step_id="bluetooth_confirm",
            description_placeholders={"name": info.name or info.address},
            errors=errors,
        )

    async def async_step_user(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Pick a device from the connectable devices Home Assistant has seen."""
        errors: dict[str, str] = {}
        if user_input is not None:
            address = user_input[CONF_ADDRESS]
            await self.async_set_unique_id(address, raise_on_progress=False)
            self._abort_if_unique_id_configured()
            try:
                dev = await self._async_probe(address)
            except _CannotConnect:
                errors["base"] = "cannot_connect"
            except NotPvvxDevice:
                errors["base"] = "not_supported"
            else:
                service_info = self._discovered.get(address)
                return self._create(
                    service_info.name if service_info else None, address, dev
                )

        current = self._async_current_ids(include_ignore=False)
        for service_info in async_discovered_service_info(self.hass, connectable=True):
            if service_info.address in current:
                continue
            self._discovered[service_info.address] = service_info
        if not self._discovered:
            return self.async_abort(reason="no_devices_found")

        # Devices with a default pvvx name first, then everything else by name.
        ordered = sorted(
            self._discovered.values(),
            key=lambda s: (
                not (s.name or "").startswith(DEFAULT_NAME_PREFIXES),
                s.name or "",
            ),
        )
        schema = probatio.Schema(
            {
                probatio.Required(CONF_ADDRESS): probatio.In(
                    {s.address: f"{s.name or s.address} ({s.address})" for s in ordered}
                )
            }
        )
        return self.async_show_form(step_id="user", data_schema=schema, errors=errors)


class PvvxOtaOptionsFlow(OptionsFlowWithReload):
    """Options: firmware channel."""

    async def async_step_init(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Manage the options."""
        if user_input is not None:
            return self.async_create_entry(data=user_input)
        schema = probatio.Schema(
            {
                probatio.Required(
                    CONF_BETA,
                    default=self.config_entry.options.get(CONF_BETA, False),
                ): bool
            }
        )
        return self.async_show_form(
            step_id="init",
            data_schema=schema,
            description_placeholders={
                "version": format_version(self.config_entry.data.get(CONF_VERSION))
                or "?"
            },
        )
