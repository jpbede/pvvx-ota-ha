"""Firmware updates for thermometers running pvvx custom firmware."""

from __future__ import annotations

from dataclasses import dataclass

from homeassistant.config_entries import ConfigEntry
from homeassistant.const import Platform
from homeassistant.core import HomeAssistant

from .const import CONF_ADDRESS, CONF_HW_ID, CONF_LAST_POLL, CONF_VERSION
from .coordinator import PvvxCoordinator, PvvxState
from .firmware import FirmwareIndex, get_firmware_index

PLATFORMS: list[Platform] = [Platform.UPDATE]


@dataclass
class PvvxRuntimeData:
    """Runtime data of a config entry."""

    coordinator: PvvxCoordinator
    index: FirmwareIndex


type PvvxConfigEntry = ConfigEntry[PvvxRuntimeData]


async def async_setup_entry(hass: HomeAssistant, entry: PvvxConfigEntry) -> bool:
    """Set up a pvvx device.

    No connection is made here: the entity restores the last known version, and
    the coordinator only starts polling a while after Home Assistant has started.
    """
    # Values read by the config flow seed the state until restore data exists.
    state = PvvxState(
        version=entry.data.get(CONF_VERSION),
        hw_id=entry.data.get(CONF_HW_ID),
        last_poll=entry.data.get(CONF_LAST_POLL),
    )
    coordinator = PvvxCoordinator(hass, entry.data[CONF_ADDRESS], state)
    entry.runtime_data = PvvxRuntimeData(coordinator, get_firmware_index(hass))
    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    entry.async_on_unload(coordinator.async_start())
    entry.async_on_unload(coordinator.async_schedule_polling())
    return True


async def async_unload_entry(hass: HomeAssistant, entry: PvvxConfigEntry) -> bool:
    """Unload a config entry."""
    return await hass.config_entries.async_unload_platforms(entry, PLATFORMS)
