"""Constants for the pvvx firmware update integration."""

from __future__ import annotations

from datetime import timedelta
from typing import Final

DOMAIN: Final = "pvvx_ota"

CONF_ADDRESS: Final = "address"
CONF_VERSION: Final = "version"
CONF_HW_ID: Final = "hw_id"
CONF_BETA: Final = "beta"
CONF_LAST_POLL: Final = "last_poll"

# GATT
CFG_CHAR_UUID: Final = "00001f1f-0000-1000-8000-00805f9b34fb"  # service 0x1F10
OTA_CHAR_UUID: Final = "00010203-0405-0607-0809-0a0b0c0d2b12"  # service ...1912
BATTERY_CHAR_UUID: Final = "00002a19-0000-1000-8000-00805f9b34fb"

CMD_GET_CONFIG: Final = 0x55

# Firmware source
RAW_BASE_URL: Final = "https://raw.githubusercontent.com/pvvx/ATC_MiThermometer/master/"
FIRMWARE_INDEX_URL: Final = RAW_BASE_URL + "firmware.json"
RELEASE_URL: Final = (
    "https://github.com/pvvx/ATC_MiThermometer#firmware-version-history"
)

# Only plain Telink BLE OTA is supported (Ext.OTA for bigger images is not).
MAX_BLE_OTA_SIZE: Final = 0x20000

# How often the installed version is re-read from the device (needs a connection).
VERSION_POLL_INTERVAL: Final = timedelta(hours=24)
# How often firmware.json is fetched.
INDEX_REFRESH_INTERVAL: Final = timedelta(hours=6)
# No connection is made until this long after Home Assistant has started, plus a
# random per-device jitter so many devices and proxies are not hit at once.
STARTUP_POLL_DELAY: Final = timedelta(minutes=10)
STARTUP_POLL_JITTER: Final = timedelta(minutes=10)
# Re-read the version this long after a flash, once the device has rebooted.
POST_FLASH_POLL_DELAY: Final = 30

MIN_BATTERY_PERCENT: Final = 40

OTA_ERRORS: Final = (
    "Success",
    "Lost one or more packets",
    "CRC error in data",
    "Writing data to flash",
    "Lost last one or more packets",
    "Timeout",
    "Firmware CRC check",
)

# Hardware ids reported by the firmware (README "ID numbers of alternative firmware").
HW_NAMES: Final[dict[int, str]] = {
    0: "LYWSD03MMC B1.4",
    1: "MHO-C401 (old)",
    2: "CGG1-M (2020/2021)",
    3: "LYWSD03MMC B1.9",
    4: "LYWSD03MMC B1.6",
    5: "LYWSD03MMC B1.7/B2.0",
    6: "CGDK2",
    7: "CGG1-M (2022)",
    8: "MHO-C401 (2022)",
    9: "MJWSD05MMC (ch)",
    10: "LYWSD03MMC B1.5",
    11: "MHO-C122",
    12: "MJWSD05MMC (en)",
    13: "MJWSD06MMC",
    14: "LYWSD03MMC B1.6 (new)",
    16: "TB03F",
    17: "TS0201",
    18: "TNKS",
    22: "TH03Z",
    27: "ZTH01",
    28: "ZTH02",
    29: "PLM1",
    30: "TH03",
    31: "LKTMZL02",
    33: "ZTH05",
    37: "ZY-ZTH02",
    38: "ZY-ZTH02Pro",
    39: "ZG-227Z",
    44: "ZG-303Z",
    45: "ZBEACON-TH01",
    46: "ZBEACON-MC",
    47: "ZBEACON-TH01 v2.0",
    49: "LYWSD02MMC",
    51: "ZG-204ZV",
    52: "TS0201 Wing",
    54: "DIY SCD41",
    58: "ZBEACON-TH01 v2.0 (SHTC3)",
    62: "MJWSD07MMC",
}


def hw_name(hw_id: int | None) -> str:
    """Return a human readable model name for a hardware id."""
    if hw_id is None:
        return "pvvx thermometer"
    return HW_NAMES.get(hw_id, f"pvvx device (hw {hw_id})")
