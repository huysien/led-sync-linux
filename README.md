# LED Sync

Synchronized RGB lighting for Linux, in the spirit of the "Sync" mode in vendor tools such as Gigabyte Control Center: set **one** effect in one place, and every checked device follows it, frame by frame. Devices that aren't synced keep their own effect. LED Sync uses [OpenRGB](https://openrgb.org) for device support (the package bundles it, nothing else to install) and adds native drivers for hardware OpenRGB 1.1 cannot drive.

> **Unofficial project.** It is not affiliated with, endorsed by, or supported by Gigabyte, Keychron, Logitech or the OpenRGB project. See [Disclaimer](#disclaimer).

## Why

Vendor "sync" on Linux usually means setting every controller to the same built-in effect, such as *Color Cycle*. Each chip then runs that effect on its own clock, so after a few minutes the motherboard is blue while the mouse is already purple, and some devices don't have the effect at all.

LED Sync **computes the colors itself and streams them** to every device. All devices render the same timestamp, so they always show the same color, including devices that don't have that effect built in.

## Features

- **Sync**: one effect (static, breathing, flashing, spectrum cycle, color shift between up to 4 colors, rainbow wave across devices, off) streamed to every checked device.
- **Per-device effects** when a device isn't following Sync, or Sync is off: either one of the device's **built-in effects** (no CPU cost) or a **software effect** rendered just for it.
- **Built-in-only devices** (devices that can't take streamed colors safely) get their own section, with an optional **Mimic Sync** that switches them to the closest built-in effect.
- **Native drivers** for hardware OpenRGB 1.1 cannot drive: Gigabyte Radeon RX 9070 XT GAMING OC (raw I2C) and Keychron K6 (Sonix HID).
- **Low overhead**: one writer thread per device that keeps only the newest frame, per-device rate caps and change detection. See [Performance](#performance).
- **Lights on/off from anywhere**: `led-sync off` / `led-sync on` (e.g. over SSH, so the LEDs don't burn all day in an empty room), the **Lights** switch on the Sync page, or the top-bar menu. Off stays off across reboots, resume and hotplug until you turn it back on.
- **Window** (GTK4 / libadwaita) with live previews, and a **top-bar icon** (StatusNotifierItem) to toggle Sync, restart effects or quit.
- **English and Vietnamese** user interface, following the system language or chosen in **☰ → Language**. The change applies immediately, tray menu included.
- **Check for Updates** from the app menu: downloads the new `.deb` from GitHub Releases, verifies it, and installs it.
- **OpenRGB included**: the `.deb` bundles OpenRGB 1.1 with its device access rules, and LED Sync starts its server by itself. Install the package and it works; OpenRGB is updated together with LED Sync.
- **Source installs**: finds an installed OpenRGB (distro package, Flatpak or AppImage). If there is none, **Set Up…** downloads the same pinned OpenRGB (checksum-verified, no `libfuse2` needed) and installs its device access rules with one password prompt.
- **Works without OpenRGB** for natively driven devices (the GPU and the Keychron K6), and keeps them running if OpenRGB stops.
- **Hotplug**: picks up devices OpenRGB detects later, and notices when the Keychron K6 is plugged back in.
- **LED counts for ARGB headers** are set in the app and stored in LED Sync's config, so they survive an OpenRGB reinstall.
- Pure Python standard library + PyGObject, plus its own minimal OpenRGB SDK client. It needs no compiled code and no pip packages.

## Supported hardware

Any device OpenRGB supports and that has a *Direct* mode can follow Sync. Devices whose Direct mode saves to flash on every update are detected automatically and moved to **Built-in effects only**.

### Tested

| Device | Driver | Follow Sync | Notes |
|---|---|---|---|
| Gigabyte B850M AORUS ELITE WIFI6E (ITE IT5711, `048d:5711`) | OpenRGB | Yes | ARGB headers start at 120 LEDs; adjustable on the device page |
| ENE DRAM (RGB RAM) | OpenRGB | Yes | Needs `acpi_enforce_resources=lax` on this AMD board |
| Logitech G102 LIGHTSYNC | OpenRGB (legacy G203 driver) | Yes | OpenRGB lists it twice. LED Sync uses the legacy G203 driver, because the HID++ 2.0 one switches the mouse to host mode and its DPI button stops working (see [Troubleshooting](#troubleshooting)) |
| Gigabyte Radeon RX 9070 XT GAMING OC (PCI subsystem `1458:2424`) | **Native**, I2C `0x75` | Yes | See [GPU notes](#gpu-rx-9070-xt-gaming-oc) |
| Keychron K6 (wired, `05ac:024f`, stock firmware) | **Native**, HID feature reports | No, built-in effects only | See [Keychron notes](#keychron-k6) |

Tried it with other hardware? Please report the result in an [issue](https://github.com/huysien/led-sync-linux/issues).

## Installation

### Option 1: Debian / Ubuntu package (recommended, amd64)

Download the `.deb` from [Releases](https://github.com/huysien/led-sync-linux/releases) and install it:

```sh
sudo apt install ./led-sync_*_amd64.deb
```

That is all. The package:
- bundles **OpenRGB 1.1** (unpacked in `/usr/lib/led-sync/openrgb`, so `libfuse2` is not needed) and starts its server automatically;
- installs OpenRGB's device access rules (`/usr/lib/udev/rules.d/60-led-sync-openrgb.rules`) and loads `i2c-dev`;
- adds **LED Sync** to the application menu and starts it hidden in the top bar at every login.

It needs Python ≥ 3.10, `python3-gi`, `gir1.2-gtk-4.0` (≥ 4.14) and `gir1.2-adw-1` (≥ 1.5), all preinstalled on Ubuntu 24.04 and later; apt installs anything missing. For the top-bar icon GNOME needs the **Ubuntu AppIndicators** extension (`ubuntu-appindicators@ubuntu.com`, on by default on Ubuntu); KDE Plasma works as is.

To build the package yourself (it downloads and verifies the pinned OpenRGB AppImage):

```sh
git clone https://github.com/huysien/led-sync-linux.git
cd led-sync-linux
./build-deb.sh
sudo apt install ./dist/led-sync_*_amd64.deb
```

### Option 2: per-user install from source

```sh
./install.sh
```

This links `~/.local/bin/led-sync` to the checkout and adds the menu entry and autostart for your user. Do not combine it with the `.deb`: the script refuses to run if the package is installed.

Source installs don't include OpenRGB. LED Sync looks for one (in this order: `openrgb_command` from the config, the copy its setup installed, `openrgb` on `PATH`, the Flatpak `org.openrgb.OpenRGB`, any `*OpenRGB*.AppImage` under `~/Applications`) and starts it with `--server --noautoconnect`. If it finds none, or OpenRGB's udev rules are missing, the window shows a banner with **Set Up…**, which:
- downloads the same pinned OpenRGB 1.1 AppImage (36 MB) from this project's release, or from codeberg.org if that fails, checks its SHA-256 and unpacks it to `~/.local/share/led-sync/openrgb/`;
- asks for your password once to install the udev rules OpenRGB generates (`/etc/udev/rules.d/60-openrgb.rules`) and load `i2c-dev` ([`ledsync/setup_root.sh`](ledsync/setup_root.sh)).

Distribution packages also work (`sudo apt install openrgb`), but Ubuntu's is OpenRGB 0.9 and may not support newer hardware such as the ITE IT5711 motherboard controller.

## Usage

Open **LED Sync** from the application menu, or run `led-sync`. Every change applies immediately and is saved to `~/.config/led-sync/config.json`.

| Page | What it does |
|---|---|
| **Sync** | Turns Sync on or off, sets the shared effect (with a live preview), and lists which devices follow it. *Advanced* sets the frame rate and the GPU update rate. |
| **Devices** | One page per streamable device: **Follow Sync**, and the device's **own effect** (built-in, or software) used when it doesn't follow Sync or Sync is off. |
| **Built-in effects only** | Devices that can't take streamed colors. **Mimic Sync** switches them to the built-in effect closest to the Sync effect while Sync is on; otherwise they run their own built-in effect. |

The **↻** button in the header (also in the tray menu) restarts every effect from the beginning, together. The **☰** menu has **Language** (System default, English, Tiếng Việt), **Check for Updates…** and **About LED Sync**, which shows the version, license and project links. Closing the window keeps LED Sync running in the top bar; use **Quit** in the tray menu to exit. On quit, streamed devices are left on the built-in effect closest to what they were showing.

### Command line

| Command | Purpose |
|---|---|
| `led-sync` | Open the window |
| `led-sync --hidden` | Run in the top bar only (used at login) |
| `led-sync off` | Turn every LED off (devices without an *Off* mode get a black frame) |
| `led-sync on` | Turn the LEDs back on |
| `led-sync status` | Show whether the lights are on or off |
| `led-sync --headless` | Run without any GUI, logging device status every 5 s |
| `led-sync --list` | List devices, whether they can stream, and their built-in effects |
| `led-sync --setup-openrgb` | Disable OpenRGB's own drivers for hardware LED Sync drives natively (also done automatically at startup) |

`on`, `off` and `status` work over SSH as well. If LED Sync is running in your desktop session, they talk to it over D-Bus (they find the session bus at `/run/user/$UID/bus` when `DBUS_SESSION_BUS_ADDRESS` isn't set). Otherwise they set the devices themselves, starting a windowless OpenRGB server if needed, and exit after a few seconds. Without the app running there is no streaming, so `on` leaves each device on its built-in effect closest to Sync. The setting is saved either way, so LED Sync started later keeps the lights off.

### Configuration file

`~/.config/led-sync/config.json` is written by the window; you can also edit it while LED Sync is not running.

| Key | Values |
|---|---|
| `language` | `auto` (system language), `en` or `vi` |
| `sync_enabled` | Sync on or off |
| `sync` | Shared effect: `effect`, `colors` (1–4 `#rrggbb`), `speed` (1–100), `brightness` (0–100) |
| `devices` | Per device: `follow_sync`, `mode` (`hardware` or `software`), `hardware` and `software` effect settings, `mimic_sync` |
| `fps` | Frame rate of the effect engine (default 30) |
| `max_fps` | Per-device-type caps, e.g. `{"gpu": 10, "dram": 20}` |
| `min_delta` | Per-device-type minimum color change before a frame is sent (`gpu`: 6) |
| `openrgb_command` | OpenRGB to start: empty (default) = find it, or a path to an executable or AppImage |
| `openrgb_host`, `openrgb_port`, `launch_openrgb` | How to reach the OpenRGB server, and whether to start one |
| `zone_sizes` | LED counts of resizable zones such as ARGB headers, per device: `{"<device key>": {"ARGB_V2_1": 120}}`. Set from the device page. |

### Updating

Choose **☰ → Check for Updates…** in the window, or **Check for Updates…** in the tray menu. LED Sync checks the [latest release](https://github.com/huysien/led-sync-linux/releases/latest) on GitHub and, if a newer version exists, shows what changed with three options:

- **Install** downloads the `.deb`, checks it against the SHA-256 checksum GitHub publishes for the file, and installs it with `apt`. The system asks for your password. Then choose **Restart Now** to restart LED Sync with the new version; the lights pause for a few seconds.
- **Open Release Page** opens the release in your browser.
- **Later** closes the dialog.

LED Sync connects to GitHub only when you choose this menu item; it never checks in the background. If you installed with `install.sh`, update with `git pull` and run `./install.sh` again.

## Performance

- Effects are evaluated **once per frame per parameter set**. With Sync, that is one color for the whole system.
- Each streamed device has **its own writer thread that keeps only the newest frame**. A slow bus (SMBus RAM, GPU I2C) drops stale frames instead of queuing them or delaying other devices.
- **Per-device-type rate caps** (`max_fps`) and **change detection** (`min_delta`): identical frames aren't resent, apart from a slow keepalive. A static color costs almost nothing.
- Built-in effects are written **once** per change, in a background thread, after the settings stop changing.

Measured on the development machine (Sync on, 5 streamed devices, window open): about **6% of one CPU core** in total, of which the GPU I2C link is ~5%, the window's live preview ~2.5% while visible, and everything else under 1%. Memory: ~150 MB for LED Sync (mostly GTK), ~31 MB for the OpenRGB server.

### GPU (RX 9070 XT GAMING OC)

The `amdgpu` driver busy-waits on I2C transfers: each 64-byte packet costs about 9 ms of CPU, and the card's controller rejects shorter packets. LED Sync therefore updates the GPU at most 10 times per second (adjustable under *Advanced*) and only when a color channel changes by at least 6. The GPU has a single logical zone, so this is hard to notice on slow effects.

If games stutter while the GPU follows Sync, uncheck it and give it a built-in effect: it then costs nothing.

### Keychron K6

The K6's stock firmware has no way to receive colors in real time. Every effect change is **written to the keyboard's flash memory**, which was confirmed by unplugging it with no software running. OpenRGB's *Custom* mode only turns its LEDs off and also persists. LED Sync therefore never streams to it: it writes a built-in effect only after the settings have been stable for one second, and **reads the stored effect first** (command `0x12`), writing only if it differs and otherwise just restarting it. When the keyboard is plugged back in, LED Sync notices within a few seconds and does the same check, so a keyboard that comes back dark gets its effect again. Probing notes and the probe tool are in [`tools/keychron_probe.py`](tools/keychron_probe.py).

## Troubleshooting

| Symptom | Fix |
|---|---|
| "OpenRGB is not installed" | Click **Set Up…** in the banner, install your distribution's `openrgb` package, or set `openrgb_command` in the config. |
| "Waiting for OpenRGB…" | OpenRGB is starting (device detection takes a few seconds), or it exits right away: run its command with `--server` in a terminal to see why. |
| Fans on ARGB headers stay dark, or only part of a fan changes | The header's LED count is too low (OpenRGB defaults to 0). Open the motherboard's page in LED Sync and raise **LED count** for that header above the real number; unused LEDs are ignored. |
| RGB RAM missing on an AMD board | Add `acpi_enforce_resources=lax` to the kernel command line (SMBus resource conflict with ACPI) and reboot. |
| Mouse DPI button does nothing | OpenRGB's Logitech HID++ driver switched the mouse to *host mode*, where the firmware leaves the DPI button to Logitech G Hub. LED Sync drives such mice through OpenRGB's legacy per-model driver instead and switches the mouse back to onboard mode at startup. To check or fix it by hand: `tools/logitech_mode.py get` / `onboard`. Unplugging the mouse also resets it. |
| GPU or keyboard misbehaves after installing on a new machine | Run `led-sync --setup-openrgb`, then restart the OpenRGB server. |
| No top-bar icon | Run `gnome-extensions enable ubuntu-appindicators@ubuntu.com`. |

### Uninstall

```sh
sudo apt remove led-sync      # if installed from the .deb
./install.sh --uninstall      # if installed with install.sh
```

Your settings in `~/.config/led-sync/` are kept. Delete that folder to remove them, and `~/.cache/led-sync/` to remove downloaded updates. OpenRGB detectors disabled by LED Sync stay disabled; re-enable them in OpenRGB's settings if needed.

## How it works

```
GTK4 window, tray icon
        │
     Engine ── plan per device: follow Sync | own software effect | built-in effect
        │      effects: color = f(shared time, LED position)
        ├── writer thread per streamed device (latest frame wins, rate cap, change detection)
        │      ├── OpenRGB SDK client (protocol 5) ── OpenRGB server ── motherboard, RAM, mouse, …
        │      └── raw I2C (AMDGPU "OEM" bus, address 0x75) ── RX 9070 XT GAMING OC
        └── built-in effects, written once per change
               ├── OpenRGB UpdateMode
               ├── GPU mode register (0x12)
               └── Keychron K6 effect pages (HID feature reports)
```

| File | Role |
|---|---|
| [`ledsync/sdk.py`](ledsync/sdk.py) | Minimal OpenRGB SDK client: enumerate controllers, switch modes, stream LED colors |
| [`ledsync/gpu_i2c.py`](ledsync/gpu_i2c.py) | RX 9070 XT GAMING OC LED controller over I2C; packet format from OpenRGB's RGB Fusion 2 Blackwell GPU driver |
| [`ledsync/keychron.py`](ledsync/keychron.py) | Keychron K6 built-in effects; command sequence from OpenRGB's Keychron driver |
| [`ledsync/devices.py`](ledsync/devices.py) | Common device interface and built-in effect lists |
| [`ledsync/effects.py`](ledsync/effects.py) | Effects as pure functions of time and LED position |
| [`ledsync/engine.py`](ledsync/engine.py) | Per-device planning, frame loop, writer threads, rate limiting |
| [`ledsync/app.py`](ledsync/app.py), [`ledsync/tray.py`](ledsync/tray.py) | Window, and tray icon (StatusNotifierItem + dbusmenu over Gio) |
| [`ledsync/openrgb_setup.py`](ledsync/openrgb_setup.py) | Disables OpenRGB's detectors for natively driven hardware |
| [`ledsync/update.py`](ledsync/update.py) | Update check against GitHub Releases and verified `.deb` download |
| [`ledsync/i18n.py`](ledsync/i18n.py), [`ledsync/locales/`](ledsync/locales/) | Translation layer and catalogs |

Device protocols come from [OpenRGB](https://gitlab.com/CalcProgrammer1/OpenRGB) (GPL-2.0-or-later) source code, which LED Sync reimplements in Python, plus the Keychron probing described above. Notes on the Sonix keyboard protocol family from [sonix-keyboard-studio](https://github.com/donglover69/sonix-keyboard-studio) guided that probing.

## Translations

The interface is available in English and Vietnamese. Strings are written in English in the code and wrapped in `_()`; each translation is a plain Python dictionary in [`ledsync/locales/`](ledsync/locales/), so no gettext tools or build step are needed. Missing entries fall back to English.

To add a language:

1. Copy `ledsync/locales/vi.py` to `ledsync/locales/<code>.py` (for example `de.py`) and translate the values. Keep `{placeholders}` unchanged.
2. Add the language to `LANGUAGES` in [`ledsync/i18n.py`](ledsync/i18n.py), with its name written in that language.
3. Run `tools/check_translations.py`. It lists missing and unused entries and placeholder mismatches; the release workflow runs it too.

## Publishing a release (maintainers)

1. Bump `VERSION` in `ledsync/__init__.py` and commit.
2. Tag and push: `git tag v1.2.3 && git push origin main v1.2.3`.

The [Release workflow](.github/workflows/release.yml) checks that the tag matches `VERSION`, checks syntax and translations, builds the `.deb` (downloading and verifying the pinned OpenRGB), and publishes a GitHub Release with generated notes and three files: the `.deb`, the OpenRGB AppImage (mirror for the setup assistant) and OpenRGB's source code. Installed copies then see it under **Check for Updates…**.

To move to a newer OpenRGB, update `OPENRGB_VERSION`, `OPENRGB_TAG`, `APPIMAGE_NAME`, `APPIMAGE_SHA256` and `APPIMAGE_SIZE` in [`ledsync/openrgb_runtime.py`](ledsync/openrgb_runtime.py), regenerate [`packaging/60-led-sync-openrgb.rules`](packaging/60-led-sync-openrgb.rules) with the new OpenRGB (`AppRun --generate-udev-rules <file>`, keeping the header comment with the new version), test, and release a new LED Sync version.

## Disclaimer

- **Not affiliated with any vendor.** "Gigabyte", "AORUS", "RGB Fusion", "Keychron", "Logitech", "LIGHTSYNC" and other product names are trademarks of their respective owners. They are used here only to say which hardware this software works with.
- **Undocumented protocols, use at your own risk.** The device protocols are not officially documented. Hardware revisions and firmware versions may behave differently. Sending data to a device could make it malfunction, and in the worst case could permanently damage it. Some devices, such as the Keychron K6, store every change in flash memory, which has limited write endurance. Using this software may affect your manufacturer warranty.
- **Performance.** Streaming colors uses some CPU, and on some systems talking to the GPU's LED controller may interfere with games. Turn devices off Sync if you notice problems.
- **No warranty.** This program is distributed in the hope that it will be useful, but **WITHOUT ANY WARRANTY**, without even the implied warranty of MERCHANTABILITY or FITNESS FOR A PARTICULAR PURPOSE. The authors are not liable for any damage to hardware, data loss, or other harm arising from its use. See sections 15–17 of the [GPL-3.0](LICENSE).

## License

Copyright © 2026 Huy Pham

This program is free software: you can redistribute it and/or modify it under the terms of the **GNU General Public License** as published by the Free Software Foundation, either **version 3** of the License, or (at your option) any later version. See [LICENSE](LICENSE).

**A free, non-commercial project.** LED Sync is a hobby project with no paid version, and it is meant to stay free for everyone. The GPL keeps it that way: anyone who distributes LED Sync, modified or not, must do so under the GPL-3.0 with the complete source code, so nobody can turn it into a closed, proprietary product. (The GPL itself does not forbid charging for copies, but whoever receives a copy is free to share it at no cost.)

**Bundled OpenRGB.** The `.deb` also contains [OpenRGB](https://gitlab.com/CalcProgrammer1/OpenRGB), a separate program that LED Sync starts and talks to over a local socket. It is distributed unmodified under its own license, **GPL-2.0** (parts are GPL-2.0-or-later), together with the libraries the official OpenRGB AppImage ships (Qt, hidapi, libusb and others), each under its own license. The corresponding OpenRGB source code is attached to every release. LED Sync's own drivers for the RX 9070 XT GAMING OC and the Keychron K6 are based on OpenRGB source files licensed GPL-2.0-or-later, which may be used under the GPL-3.0.
