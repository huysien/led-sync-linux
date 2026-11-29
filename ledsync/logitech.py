# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 Huy Pham
"""Logitech HID++ 2.0: put a mouse back into onboard mode (feature 0x8100).

OpenRGB's HID++ driver switches a mouse to host mode when it takes direct LED
control. In host mode the firmware leaves buttons such as DPI cycling to software
(Logitech G Hub), so on Linux the DPI button stops working. LED Sync drives such mice
through the legacy per-model driver instead, and uses this to undo a host-mode switch
left behind by OpenRGB or an earlier LED Sync. Onboard mode is the factory default.
"""
from __future__ import annotations

import glob
import os
import select
import time

LONG = 0x11            # HID++ long report, 20 bytes
SWID = 0x0B            # software id (low nibble of the function byte)
FEATURE_ONBOARD_PROFILES = 0x8100
MODE_ONBOARD, MODE_HOST = 1, 2


def _request(fd, index: int, fn: int, params: bytes = b'', timeout: float = 1.0):
    os.write(fd, (bytes([LONG, 0xFF, index, (fn & 0xF0) | SWID]) + params).ljust(20, b'\0'))
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:   # LED traffic from OpenRGB may interleave
        if not select.select([fd], [], [], 0.1)[0]:
            continue
        data = os.read(fd, 64)
        if len(data) >= 4 and data[0] in (0x10, 0x11) and data[1] == 0xFF:
            if data[2] == 0xFF and data[3] == index:          # HID++ 2.0 error reply
                return None
            if data[2] == index and data[3] == ((fn & 0xF0) | SWID):
                return data[4:]
    return None


def hidraw_paths(hid_location: str) -> list[str]:
    """All hidraw nodes of the USB device behind an OpenRGB 'HID: /dev/hidrawN' location
    (the HID++ interface may be a sibling of the one OpenRGB reports)."""
    node = hid_location.removeprefix('HID:').strip()
    sys_dev = os.path.realpath(f'/sys/class/hidraw/{os.path.basename(node)}/device')
    usb_dev = os.path.dirname(os.path.dirname(sys_dev))    # .../<usb>/<iface>/<hid>
    found = glob.glob(os.path.join(usb_dev, '*', '*', 'hidraw', 'hidraw*'))
    return sorted('/dev/' + os.path.basename(p) for p in found) or [node]


def ensure_onboard_mode(hid_location: str) -> bool | None:
    """Switch to onboard mode if the mouse is in host mode. Returns True if it switched,
    False if it already was onboard, None if no HID++ OnboardProfiles was reachable."""
    for path in hidraw_paths(hid_location):
        try:
            fd = os.open(path, os.O_RDWR)
        except OSError:
            continue
        try:
            resp = _request(fd, 0x00, 0x00, bytes([FEATURE_ONBOARD_PROFILES >> 8,
                                                  FEATURE_ONBOARD_PROFILES & 0xFF]))
            if not resp or not resp[0]:
                continue
            idx = resp[0]
            mode = _request(fd, idx, 0x20)
            if mode and mode[0] == MODE_ONBOARD:
                return False
            _request(fd, idx, 0x10, bytes([MODE_ONBOARD]))
            return True
        except OSError:          # not the HID++ interface
            continue
        finally:
            os.close(fd)
    return None
