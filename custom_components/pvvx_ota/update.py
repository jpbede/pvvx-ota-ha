"""Update entity for pvvx thermometers."""

from __future__ import annotations

from dataclasses import asdict, dataclass
from datetime import datetime
import logging
from typing import Any

from bleak.exc import BleakError
from bleak_retry_connector import BleakNotFoundError
from homeassistant.components.bluetooth import async_ble_device_from_address
from homeassistant.components.bluetooth.passive_update_coordinator import (
    PassiveBluetoothCoordinatorEntity,
)
from homeassistant.components.update import (
    RELEASE_NOTES_MESSAGE_DO_NOT_INTERRUPT,
    UpdateDeviceClass,
    UpdateEntity,
    UpdateEntityFeature,
    UpdateReleaseNotesMessage,
    UpdateReleaseNotesMessageSeverity,
)
from homeassistant.core import HomeAssistant, callback
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import area_registry as ar, device_registry as dr
from homeassistant.helpers.device_registry import CONNECTION_BLUETOOTH, DeviceInfo
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback
from homeassistant.helpers.event import async_call_later, async_track_time_interval
from homeassistant.helpers.restore_state import ExtraStoredData

from . import PvvxConfigEntry
from .const import (
    CONF_ADDRESS,
    CONF_BETA,
    DOMAIN,
    INDEX_REFRESH_INTERVAL,
    MIN_BATTERY_PERCENT,
    POST_FLASH_POLL_DELAY,
    RELEASE_URL,
)
from .coordinator import PvvxCoordinator, PvvxState
from .device import PvvxError, async_flash
from .firmware import FirmwareIndex, FirmwareRelease
from .protocol import format_version

_LOGGER = logging.getLogger(__name__)

PARALLEL_UPDATES = 1

# Shown above the release notes in the update dialog (HA 2026.12+).
RELEASE_NOTES_MESSAGE_BATTERY = UpdateReleaseNotesMessage(
    translation_domain=DOMAIN,
    translation_key="battery_level",
    severity=UpdateReleaseNotesMessageSeverity.WARNING,
    translation_placeholders={"min_battery": str(MIN_BATTERY_PERCENT)},
)
RELEASE_NOTES_MESSAGE_STAY_IN_RANGE = UpdateReleaseNotesMessage(
    translation_domain=DOMAIN,
    translation_key="stay_in_range",
)
RELEASE_NOTES_MESSAGE_CHECK_SETTINGS = UpdateReleaseNotesMessage(
    translation_domain=DOMAIN,
    translation_key="check_settings",
)
RELEASE_NOTES_MESSAGE_BETA = UpdateReleaseNotesMessage(
    translation_domain=DOMAIN,
    translation_key="beta_firmware",
    severity=UpdateReleaseNotesMessageSeverity.WARNING,
)


@dataclass
class PvvxExtraStoredData(ExtraStoredData):
    """Version info kept across restarts so no connection is needed at startup."""

    version: int | None
    hw_id: int | None
    last_poll: float | None

    def as_dict(self) -> dict[str, Any]:
        """Return a dict representation."""
        return asdict(self)

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> PvvxExtraStoredData:
        """Create from a dict."""
        return cls(data.get("version"), data.get("hw_id"), data.get("last_poll"))


async def async_setup_entry(
    hass: HomeAssistant,
    entry: PvvxConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Set up the update entity."""
    data = entry.runtime_data
    async_add_entities(
        [
            PvvxUpdateEntity(
                data.coordinator,
                data.index,
                beta=entry.options.get(CONF_BETA, False),
                device_name=entry.title,
                suggested_area=_sensor_area(hass, entry),
            )
        ]
    )


def _sensor_area(hass: HomeAssistant, entry: PvvxConfigEntry) -> str | None:
    """Area of the device another integration (BTHome, xiaomi_ble) has for this MAC.

    Only a suggestion: the registry applies it when our device is first created.
    """
    area_registry = ar.async_get(hass)
    for device in dr.async_get(hass).async_get_devices(
        connections={(CONNECTION_BLUETOOTH, entry.data[CONF_ADDRESS])}
    ):
        if device.config_entry_id == entry.entry_id or device.area_id is None:
            continue
        if (area := area_registry.async_get_area(device.area_id)) is not None:
            return area.name
    return None


class PvvxUpdateEntity(
    PassiveBluetoothCoordinatorEntity[PvvxCoordinator], UpdateEntity
):
    """Firmware update for a pvvx thermometer."""

    _attr_has_entity_name = True
    _attr_translation_key = "firmware"
    _attr_device_class = UpdateDeviceClass.FIRMWARE
    # The frontend formats update_percentage with this many decimals (default 0).
    _attr_display_precision = 1
    _attr_supported_features = (
        UpdateEntityFeature.INSTALL
        | UpdateEntityFeature.PROGRESS
        | UpdateEntityFeature.RELEASE_NOTES
        # Lets update.install take a version, so the current firmware can be
        # re-flashed. Only the latest version from firmware.json is accepted.
        | UpdateEntityFeature.SPECIFIC_VERSION
    )
    _attr_release_url = RELEASE_URL
    _attr_title = "pvvx ATC_MiThermometer"

    def __init__(
        self,
        coordinator: PvvxCoordinator,
        index: FirmwareIndex,
        *,
        beta: bool,
        device_name: str,
        suggested_area: str | None = None,
    ) -> None:
        """Initialize."""
        super().__init__(coordinator)
        self._index = index
        self._beta = beta
        self._last_percent: float | None = None
        address = coordinator.address
        self._attr_unique_id = f"{address}-firmware"
        # Linked by MAC, so it joins the device BTHome / xiaomi_ble already created.
        self._attr_device_info = DeviceInfo(
            connections={(CONNECTION_BLUETOOTH, address)},
            name=device_name,
            suggested_area=suggested_area,
        )

    @property
    def _state(self) -> PvvxState:
        return self.coordinator.state

    async def async_added_to_hass(self) -> None:
        """Restore the last known version and start refreshing the index."""
        await super().async_added_to_hass()
        if (extra := await self.async_get_last_extra_data()) is not None:
            restored = PvvxExtraStoredData.from_dict(extra.as_dict())
            if restored.version is not None:
                self._state.version = restored.version
            if restored.hw_id is not None:
                self._state.hw_id = restored.hw_id
            if restored.last_poll is not None:
                self._state.last_poll = restored.last_poll
        self._state.restored = True

        self.async_on_remove(
            async_track_time_interval(
                self.hass, self._async_refresh_index, INDEX_REFRESH_INTERVAL
            )
        )
        self.hass.async_create_background_task(
            self._async_refresh_index(), f"pvvx_ota index {self.coordinator.address}"
        )

    async def _async_refresh_index(self, _now: datetime | None = None) -> None:
        await self._index.async_refresh()
        self.async_write_ha_state()

    @property
    def extra_restore_state_data(self) -> PvvxExtraStoredData:
        """Persist version info."""
        return PvvxExtraStoredData(
            self._state.version, self._state.hw_id, self._state.last_poll
        )

    @property
    def available(self) -> bool:
        """Available whenever the installed version is known.

        The device only advertises now and then, so being out of range for a
        while must not make the entity unavailable.
        """
        return self._state.version is not None

    @property
    def _release(self) -> FirmwareRelease | None:
        return self._index.release_for(self._state.hw_id, self._beta)

    @property
    def installed_version(self) -> str | None:
        """Version installed on the device."""
        return format_version(self._state.version)

    @property
    def latest_version(self) -> str | None:
        """Latest version offered for this hardware."""
        if (release := self._release) is None:
            # Unknown index or unsupported hardware: offer nothing.
            return self.installed_version
        return format_version(release.version)

    @property
    def release_summary(self) -> str | None:
        """Short summary shown in the update dialog."""
        if (release := self._release) is None:
            return None
        return f"Firmware image {release.path.rsplit('/', 1)[-1]}"

    @property
    def release_notes_messages(self) -> tuple[UpdateReleaseNotesMessage, ...]:
        """Guidance shown above the release notes."""
        messages = [
            RELEASE_NOTES_MESSAGE_DO_NOT_INTERRUPT,
            RELEASE_NOTES_MESSAGE_BATTERY,
            RELEASE_NOTES_MESSAGE_STAY_IN_RANGE,
        ]
        if (release := self._release) is not None and release.beta:
            messages.insert(0, RELEASE_NOTES_MESSAGE_BETA)
        messages.append(RELEASE_NOTES_MESSAGE_CHECK_SETTINGS)
        return tuple(messages)

    async def async_release_notes(self) -> str | None:
        """Release notes."""
        if (release := self._release) is None:
            return None
        return (
            f"Firmware **{format_version(release.version)}** for this device: "
            f"`{release.path}`.\n\n"
            f"See the [version history]({RELEASE_URL}) for the changes."
        )

    @callback
    def _progress(self, percent: float) -> None:
        # One decimal: a transfer has thousands of blocks, so whole percents
        # would leave the progress bar standing still for long stretches.
        value = round(percent, 1)
        if value != self._last_percent:
            self._last_percent = value
            self._attr_update_percentage = value
            self.async_write_ha_state()

    async def async_install(
        self, version: str | None, backup: bool, **kwargs: Any
    ) -> None:
        """Flash the latest firmware."""
        coordinator = self.coordinator
        if coordinator.lock.locked():
            raise HomeAssistantError("The device is busy, try again shortly")

        await self._index.async_refresh()
        release = self._release
        if release is None:
            raise HomeAssistantError("No firmware is available for this hardware")
        if version is not None and version != format_version(release.version):
            raise HomeAssistantError(
                f"Only version {format_version(release.version)} can be installed"
            )
        image = await self._index.async_get_image(release)

        ble_device = async_ble_device_from_address(
            self.hass, coordinator.address, connectable=True
        )
        if ble_device is None:
            raise HomeAssistantError(
                "The device is not in range of a connectable Bluetooth adapter or proxy"
            )

        async with coordinator.lock:
            self._attr_in_progress = True
            self._attr_update_percentage = 0.0
            self._last_percent = 0.0
            self.async_write_ha_state()
            try:
                await async_flash(
                    ble_device,
                    image,
                    expected_hw_id=self._state.hw_id,
                    min_battery=MIN_BATTERY_PERCENT,
                    progress=self._progress,
                )
            except PvvxError as err:
                raise HomeAssistantError(str(err)) from err
            except (BleakError, BleakNotFoundError, TimeoutError) as err:
                raise HomeAssistantError(
                    f"Bluetooth error during the update ({err}); "
                    "the device keeps its previous firmware"
                ) from err
            finally:
                self._attr_in_progress = False
                self._attr_update_percentage = None
                self._last_percent = None
                self.async_write_ha_state()

        # Assume success until the device confirms after its reboot.
        self._state.version = release.version
        self.async_write_ha_state()

        @callback
        def _request_poll(_now: datetime) -> None:
            coordinator.request_poll()

        self.async_on_remove(
            async_call_later(self.hass, POST_FLASH_POLL_DELAY, _request_poll)
        )
