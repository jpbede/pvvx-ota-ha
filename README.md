# pvvx Firmware Update for Home Assistant

A custom integration that adds a firmware **update entity** for every Bluetooth
thermometer running [pvvx's ATC_MiThermometer](https://github.com/pvvx/ATC_MiThermometer)
custom firmware: LYWSD03MMC, MHO-C401, CGG1, CGDK2, MJWSD05/06MMC, TS0201 and the
other Telink-based devices listed in pvvx's `firmware.json`.

It speaks the same Telink OTA protocol as
[TelinkMiFlasher](https://pvvx.github.io/ATC_MiThermometer/TelinkMiFlasher.html)
and `utils/ble_ota.py`, and works with a local Bluetooth adapter or
**ESPHome Bluetooth proxies**.

## Install

[![Open your Home Assistant instance and open this repository in HACS.](https://my.home-assistant.io/badges/hacs_repository.svg)](https://my.home-assistant.io/redirect/hacs_repository/?owner=jpbede&repository=pvvx-ota-ha&category=integration)

1. Open the Home Assistant Marketplace (or HACS) and search for **pvvx Firmware Update**.
2. Select it and choose **Download**.
3. Restart Home Assistant.

If the integration does not show up in the search yet, add
`https://github.com/jpbede/pvvx-ota-ha` as a custom repository of type *Integration*
in HACS and install it from there. Without HACS, copy `custom_components/pvvx_ota`
into your `config/custom_components` folder and restart.

It needs Home Assistant 2026.12 or newer (it uses the release notes messages of the update dialog).

## Setup

Devices with the firmware's default names (`ATC_…`, `MHO_…`, `CGG_…`, …) are
discovered automatically. Renamed devices can be added from
**Settings → Devices & services → Add integration → pvvx Firmware Update**.
During setup Home Assistant connects once to read the firmware version and the
hardware id. The update entity joins the device that BTHome or Xiaomi BLE already
created for the same MAC address.

### Bluetooth proxies

Flashing and version checks need a *connectable* path to the device. With ESPHome
proxies, enable active connections:

```yaml
bluetooth_proxy:
  active: true
```

## How it works

- **Installed version**: read over GATT with command `0x55` on characteristic
  `0x1F1F`. It is kept across restarts (restore state), so starting Home Assistant
  never connects to a thermometer. Version checks are only enabled 10–20 minutes
  after Home Assistant has started (random per device, so proxies are not hit by all
  devices at once). After that the version is re-read at most once every 24 h, and
  only when the device is advertising. A check right after an update is not delayed.
- **Latest version**: taken from
  [`firmware.json`](https://github.com/pvvx/ATC_MiThermometer/blob/master/firmware.json),
  refreshed every 6 h. The image is chosen by the device's hardware id, exactly like
  the web flasher. A beta channel can be enabled in the integration options; it is
  used when `firmware.json` lists beta images for that hardware.
- **Update dialog**: above the release notes, Home Assistant shows warnings not to
  interrupt the update and to keep the battery above 40 %, a note that the device must
  stay in range of an adapter or proxy, a reminder to check the settings afterwards,
  and a warning when a beta image is offered.
- **Install**: the image is downloaded and checked (Telink signature, header size,
  CRC32). Home Assistant reconnects and confirms the hardware id. It refuses to flash
  when the battery is below 40 %. Then it streams the 16-byte OTA blocks, with a
  status check every 8 blocks. A transfer takes a few minutes; if it is interrupted,
  the device keeps its old firmware.
- **Re-flash**: to flash the current firmware again (e.g. when the device is already
  up to date), call `update.install` with the latest version from Developer tools →
  Actions:

  ```yaml
  action: update.install
  target:
    entity_id: update.<device>_firmware
  data:
    version: "5.9"
  ```

  Only the latest version from `firmware.json` (or the beta, if enabled) is accepted.

Not supported: the first flash from stock Xiaomi firmware (use the web flasher once),
images over 128 KB that need Ext.OTA, Zigbee images, and THB2/PHY62x2 devices.

## Development

```bash
uv venv -p 3.14 .venv
uv pip install -p .venv -r requirements_test.txt
.venv/bin/pytest
```

The brand icon PNGs live in `custom_components/pvvx_ota/brand/` (Home Assistant serves
them locally). Their source is `assets/icon.svg`; it is kept outside `brand/` because
hassfest only allows the PNG brand files there. Edit it, then regenerate the PNGs:

```bash
rsvg-convert -w 256 -h 256 assets/icon.svg -o custom_components/pvvx_ota/brand/icon.png
rsvg-convert -w 512 -h 512 assets/icon.svg -o custom_components/pvvx_ota/brand/icon@2x.png
```

## License

MIT, see [LICENSE](LICENSE). The OTA protocol and image checks are ported from
[pvvx/ATC_MiThermometer](https://github.com/pvvx/ATC_MiThermometer) (TelinkMiFlasher
and `utils/ble_ota.py`). Thanks to pvvx for the firmware and the flasher.
