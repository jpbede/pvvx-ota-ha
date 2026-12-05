"""Access to the pvvx firmware index (firmware.json) and firmware images."""

from __future__ import annotations

import asyncio
from dataclasses import dataclass
import json
import logging
import time

import aiohttp
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers.aiohttp_client import async_get_clientsession

from .const import DOMAIN, FIRMWARE_INDEX_URL, INDEX_REFRESH_INTERVAL, RAW_BASE_URL
from .protocol import InvalidFirmware, validate_image

_LOGGER = logging.getLogger(__name__)

TIMEOUT = aiohttp.ClientTimeout(total=60)


@dataclass(frozen=True, slots=True)
class FirmwareRelease:
    """The firmware offered for one hardware id."""

    version: int
    path: str
    beta: bool = False

    @property
    def url(self) -> str:
        """Download URL of the image."""
        if self.path.startswith("https:"):
            return self.path
        return RAW_BASE_URL + self.path


def _pick(files: list[str] | None, hw_id: int) -> str | None:
    if not files or hw_id >= len(files):
        return None
    path = files[hw_id]
    if not path or not path.endswith(".bin"):
        return None
    return path


class FirmwareIndex:
    """Cached firmware.json, shared by all config entries."""

    def __init__(self, hass: HomeAssistant) -> None:
        """Initialize."""
        self._hass = hass
        self._data: dict | None = None
        self._fetched: float = 0.0
        self._lock = asyncio.Lock()
        self._images: dict[str, bytes] = {}

    @property
    def loaded(self) -> bool:
        """Return True once the index was fetched at least once."""
        return self._data is not None

    async def async_refresh(self, force: bool = False) -> None:
        """Fetch firmware.json unless the cached copy is still fresh."""
        async with self._lock:
            age = time.monotonic() - self._fetched
            if (
                not force
                and self._data is not None
                and age < INDEX_REFRESH_INTERVAL.total_seconds()
            ):
                return
            session = async_get_clientsession(self._hass)
            try:
                async with session.get(FIRMWARE_INDEX_URL, timeout=TIMEOUT) as resp:
                    resp.raise_for_status()
                    # raw.githubusercontent serves text/plain
                    data = json.loads(await resp.text())
            except (aiohttp.ClientError, TimeoutError, ValueError) as err:
                _LOGGER.warning("Could not fetch pvvx firmware index: %s", err)
                return
            if not isinstance(data, dict) or "version" not in data:
                _LOGGER.warning("Unexpected pvvx firmware index format")
                return
            self._data = data
            self._fetched = time.monotonic()
            self._images.clear()

    def release_for(self, hw_id: int | None, beta: bool) -> FirmwareRelease | None:
        """Return the firmware offered for a hardware id, or None if unsupported."""
        if self._data is None or hw_id is None:
            return None
        if beta and self._data.get("betaver") is not None:
            path = _pick(self._data.get("betafw"), hw_id)
            if path:
                return FirmwareRelease(int(self._data["betaver"]), path, beta=True)
        path = _pick(self._data.get("custom"), hw_id)
        if path is None:
            return None
        return FirmwareRelease(int(self._data["version"]), path)

    async def async_get_image(self, release: FirmwareRelease) -> bytes:
        """Download and validate a firmware image."""
        if (image := self._images.get(release.url)) is not None:
            return image
        session = async_get_clientsession(self._hass)
        try:
            async with session.get(release.url, timeout=TIMEOUT) as resp:
                resp.raise_for_status()
                image = await resp.read()
        except (aiohttp.ClientError, TimeoutError) as err:
            raise HomeAssistantError(
                f"Could not download firmware {release.path}: {err}"
            ) from err
        try:
            validate_image(image)
        except InvalidFirmware as err:
            raise HomeAssistantError(
                f"Downloaded firmware {release.path} is invalid: {err}"
            ) from err
        self._images[release.url] = image
        return image


def get_firmware_index(hass: HomeAssistant) -> FirmwareIndex:
    """Return the shared firmware index."""
    data = hass.data.setdefault(DOMAIN, {})
    if (index := data.get("index")) is None:
        index = data["index"] = FirmwareIndex(hass)
    return index
