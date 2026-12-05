"""Coordinator that re-reads the firmware version while a device is in range."""

from __future__ import annotations

import asyncio
from dataclasses import dataclass
import logging
import random
import time

from homeassistant.components.bluetooth import (
    BluetoothScanningMode,
    BluetoothServiceInfoBleak,
    async_ble_device_from_address,
)
from homeassistant.components.bluetooth.active_update_coordinator import (
    ActiveBluetoothDataUpdateCoordinator,
)
from homeassistant.core import CALLBACK_TYPE, HomeAssistant, callback
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers.event import async_call_later
from homeassistant.helpers.start import async_at_started

from .const import STARTUP_POLL_DELAY, STARTUP_POLL_JITTER, VERSION_POLL_INTERVAL
from .device import PvvxInfo, async_read_info

_LOGGER = logging.getLogger(__name__)

# Minimum time between connection attempts, so a device that is out of reach
# of any connectable adapter is not hammered on every advertisement.
RETRY_BACKOFF = 15 * 60


@dataclass
class PvvxState:
    """Last known device state; persisted through the entity's restore data."""

    version: int | None = None
    hw_id: int | None = None
    last_poll: float | None = None  # wall-clock timestamp of the last successful read
    restored: bool = False  # True once the entity restored its state
    force_poll: bool = False


class PvvxCoordinator(ActiveBluetoothDataUpdateCoordinator[PvvxState]):
    """Polls the firmware version over GATT at most once per interval.

    It never connects at startup: the entity restores the last known version,
    and polling is only enabled STARTUP_POLL_DELAY (plus jitter) after Home
    Assistant has started. After that a poll happens only when an advertisement
    is seen and the last successful read is older than VERSION_POLL_INTERVAL.
    """

    def __init__(self, hass: HomeAssistant, address: str, state: PvvxState) -> None:
        """Initialize."""
        self.state = state
        self.lock = asyncio.Lock()  # serializes polling and flashing
        super().__init__(
            hass,
            _LOGGER,
            address=address,
            mode=BluetoothScanningMode.PASSIVE,
            needs_poll_method=self._needs_poll,
            poll_method=self._poll,
            connectable=True,
        )
        self.data = state
        self._last_attempt: float | None = None
        self.polling_enabled = False

    @callback
    def async_schedule_polling(self) -> CALLBACK_TYPE:
        """Enable polling some time after Home Assistant has started."""
        cancel_timer: CALLBACK_TYPE | None = None

        @callback
        def _enable(_now: object) -> None:
            nonlocal cancel_timer
            cancel_timer = None
            self.polling_enabled = True
            _LOGGER.debug("%s: version polling enabled", self.address)

        @callback
        def _started(_hass: HomeAssistant) -> None:
            nonlocal cancel_timer
            delay = STARTUP_POLL_DELAY.total_seconds() + random.uniform(
                0, STARTUP_POLL_JITTER.total_seconds()
            )
            _LOGGER.debug("%s: version polling starts in %.0f s", self.address, delay)
            cancel_timer = async_call_later(self.hass, delay, _enable)

        cancel_started = async_at_started(self.hass, _started)

        @callback
        def _cancel() -> None:
            cancel_started()
            if cancel_timer is not None:
                cancel_timer()

        return _cancel

    @callback
    def _needs_poll(
        self, service_info: BluetoothServiceInfoBleak, _poll_age: float | None
    ) -> bool:
        if not self.polling_enabled or not self.state.restored or self.lock.locked():
            return False
        if (
            self._last_attempt is not None
            and time.monotonic() - self._last_attempt < RETRY_BACKOFF
        ):
            return False
        if self.state.force_poll:
            return True
        if self.state.last_poll is None:
            return True
        return (
            time.time() - self.state.last_poll > VERSION_POLL_INTERVAL.total_seconds()
        )

    async def _poll(self, service_info: BluetoothServiceInfoBleak) -> PvvxState:
        if self.lock.locked():
            return self.state
        self._last_attempt = time.monotonic()
        async with self.lock:
            info = await self.async_read_info()
        self.apply_info(info)
        return self.state

    async def async_read_info(self) -> PvvxInfo:
        """Connect to the device and read version and hardware id."""
        ble_device = async_ble_device_from_address(
            self.hass, self.address, connectable=True
        )
        if ble_device is None:
            raise HomeAssistantError(
                f"No connectable Bluetooth adapter or proxy can reach {self.address}"
            )
        return await async_read_info(ble_device)

    @callback
    def apply_info(self, info: PvvxInfo) -> None:
        """Store freshly read device info."""
        self.state.version = info.version
        if info.hw_id is not None:
            self.state.hw_id = info.hw_id
        self.state.last_poll = time.time()
        self.state.force_poll = False

    @callback
    def request_poll(self) -> None:
        """Poll at the next advertisement, regardless of the interval.

        Used after a user-started flash, so it also lifts the startup delay.
        """
        self.state.force_poll = True
        self.polling_enabled = True
        self._last_attempt = None
