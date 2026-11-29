#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 Huy Pham
"""Read or set the onboard/host mode of a Logitech HID++ 2.0 mouse (feature 0x8100).

In host mode (2) the mouse leaves button handling such as DPI cycling to software
(Logitech G Hub); in onboard mode (1) the firmware handles them itself. OpenRGB's
HID++ driver switches the mouse to host mode when it takes direct LED control.

Usage: logitech_mode.py [get | onboard | host] [VID:PID]   (default 046D:C092, G102)
"""
import glob
import os
import select
import sys
import time

SWID = 0x0B          # software id in the low nibble of the function byte
LONG = 0x11          # HID++ long report (20 bytes)


def find_hidraw(vid_pid: str) -> list[str]:
    want = 'HID_ID=0003:0000{}:0000{}'.format(*vid_pid.upper().split(':'))
    out = []
    for h in sorted(glob.glob('/sys/class/hidraw/hidraw*')):
        try:
            ue = open(os.path.join(h, 'device', 'uevent')).read()
        except OSError:
            continue
        if want in ue:
            out.append('/dev/' + os.path.basename(h))
    return out


def request(fd, index: int, fn: int, params: bytes = b'', timeout=1.0) -> bytes | None:
    pkt = bytes([LONG, 0xFF, index, (fn & 0xF0) | SWID]) + params
    os.write(fd, pkt.ljust(20, b'\0'))
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:      # other traffic (LED updates) may interleave
        r, _, _ = select.select([fd], [], [], 0.1)
        if not r:
            continue
        data = os.read(fd, 64)
        if len(data) >= 4 and data[0] in (0x10, 0x11) and data[1] == 0xFF:
            if data[2] == 0xFF and data[3] == index:                  # HID++ 2.0 error
                return None
            if data[2] == index and data[3] == ((fn & 0xF0) | SWID):
                return data[4:]
    return None


def feature_index(fd, feature: int) -> int | None:
    resp = request(fd, 0x00, 0x00, bytes([feature >> 8, feature & 0xFF]))   # IRoot.getFeature
    return resp[0] if resp and resp[0] else None


def main():
    action = sys.argv[1] if len(sys.argv) > 1 else 'get'
    vid_pid = sys.argv[2] if len(sys.argv) > 2 else '046D:C092'
    for path in find_hidraw(vid_pid):
        try:
            fd = os.open(path, os.O_RDWR)
        except OSError:
            continue
        try:
            try:
                idx = feature_index(fd, 0x8100)
            except OSError:          # not the HID++ interface (e.g. the plain mouse one)
                continue
            if idx is None:
                continue
            if action in ('onboard', 'host'):
                request(fd, idx, 0x10, bytes([1 if action == 'onboard' else 2]))
            mode = request(fd, idx, 0x20)
            name = {1: 'onboard', 2: 'host'}.get(mode[0] if mode else 0, 'unknown')
            print(f'{path}: OnboardProfiles index {idx:#04x}, mode = {mode[0] if mode else "?"} ({name})')
            return 0
        finally:
            os.close(fd)
    print(f'no HID++ 2.0 device with OnboardProfiles found for {vid_pid}')
    return 1


if __name__ == '__main__':
    sys.exit(main())
