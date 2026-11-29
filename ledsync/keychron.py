# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 Huy Pham
"""Native driver for the Keychron K6 (Sonix SN32, stock firmware) built-in lighting effects.

The stock firmware has no direct/streaming color path (probed: op 0x20 and the F1 sync
commands are rejected, and OpenRGB's "Custom" per-key mode just turns the LEDs off).
Every effect change is stored in the keyboard's flash, so callers must change the effect
rarely (LED Sync applies it at most once per settings change, debounced).

Command sequence mirrors OpenRGB's KeychronKeyboardController::SetMode:
  04 19 (customization off) -> 04 13 [8]=0x12 (effect pages follow)
  -> 5 pages x 4 effect entries -> 3 empty pages -> 9 per-key color pages
  -> active effect entry -> 04 02 (end) -> 04 F0 (start effect)
Every packet is a 64-byte feature report (report id 0), each followed by a 10 ms pause;
commands are followed by a feature-report read (status in byte 3: 01 ok, ff rejected).
"""
from __future__ import annotations

import fcntl
import glob
import os
import time

VID_PID = '05AC:0000024F'   # Keychron K6 in wired mode (reports Apple IDs)
HEADER = 0x04
CMD_END = 0x02
CMD_READ_EFFECT_PAGES = 0x12   # read back what CMD_EFFECT_PAGE wrote (read-only)
CMD_EFFECT_PAGE = 0x13
CMD_CUSTOMIZATION_ON = 0x18
CMD_CUSTOMIZATION_OFF = 0x19
CMD_START_EFFECT = 0xF0
EFFECT_PAGES = 0x12
CHECK_L, CHECK_H = 0xAA, 0x55

# Built-in effects, in the order the firmware's effect table expects (20 entries).
EFFECTS = {
    'static': 0x01, 'keystroke_light_up': 0x02, 'keystroke_dim': 0x03, 'sparkle': 0x04,
    'rain': 0x05, 'random_colors': 0x06, 'breathing': 0x07, 'spectrum_cycle': 0x08,
    'ring_gradient': 0x09, 'vertical_gradient': 0x0A, 'rainbow_wave': 0x0B,
    'around_edges': 0x0C, 'keystroke_h_lines': 0x0D, 'keystroke_tilted_lines': 0x0E,
    'keystroke_ripples': 0x0F, 'sequence': 0x10, 'wave_line': 0x11, 'tilted_lines': 0x12,
    'back_and_forth': 0x13, 'off': 0x80,
}
TABLE = list(EFFECTS.values())
MAX_LEVEL = 0x0F


def _ioc(nr, size):
    return (3 << 30) | (size << 16) | (ord('H') << 8) | nr


def find_hidraw() -> str | None:
    for h in sorted(glob.glob('/sys/class/hidraw/hidraw*')):
        try:
            ue = open(os.path.join(h, 'device', 'uevent')).read()
        except OSError:
            continue
        # 05ac:024f is also a genuine Apple Aluminium keyboard (the K6 borrows Apple's IDs
        # in Mac mode), so require the Keychron product name as well.
        name = next((ln[9:] for ln in ue.splitlines() if ln.startswith('HID_NAME=')), '')
        if VID_PID in ue and 'input0' in ue and 'Keychron' in name and 'K6' in name:
            return '/dev/' + os.path.basename(h)
    return None


class KeychronK6:
    def __init__(self, path: str):
        self.path = path

    def _send(self, fd, data):
        buf = bytearray(65)
        buf[1:1 + len(data)] = bytes(data)
        fcntl.ioctl(fd, _ioc(0x06, 65), buf)
        time.sleep(0.01)

    def _read(self, fd) -> bytes:
        buf = bytearray(65)
        fcntl.ioctl(fd, _ioc(0x07, 65), buf)
        time.sleep(0.01)
        return bytes(buf[1:])

    def _cmd(self, fd, c, extra=None) -> int:
        pkt = bytearray(64)
        pkt[0], pkt[1] = HEADER, c
        for i, b in (extra or {}).items():
            pkt[i] = b
        self._send(fd, pkt)
        # Replies come from a queue: skip anything left over from an earlier exchange
        # until the echo of this command (04 <cmd> 00 <status>) arrives.
        for _ in range(40):
            reply = self._read(fd)
            if reply[0] == HEADER and reply[1] == c:
                return reply[3]
        return 0xFF

    def read_active(self) -> dict | None:
        """Read the stored active effect without writing anything.

        The firmware answers 0x12 with the same 18 pages 0x13 writes: 5 pages of the effect
        table, 3 empty, 9 pages of per-key colors ([80 R G B] slots), then the active effect
        entry. Whether an echo of the command comes first varies, so the active entry is
        found by content: the first page with the AA 55 check code after the color pages.
        Returns {'effect', 'rgb', 'brightness', 'period'} or None if unreadable.
        """
        fd = os.open(self.path, os.O_RDWR)
        try:
            self._cmd(fd, CMD_END)       # close any half-finished exchange (harmless)
            pkt = bytearray(64)
            pkt[0], pkt[1], pkt[8] = HEADER, CMD_READ_EFFECT_PAGES, EFFECT_PAGES
            self._send(fd, pkt)
            replies = [self._read(fd) for _ in range(EFFECT_PAGES + 2)]
            self._cmd(fd, CMD_END)
        finally:
            os.close(fd)

        def is_color_page(p):
            return p[0] == 0x80 and p[4] == 0x80 and p[8] == 0x80

        last_color = max((i for i, p in enumerate(replies) if is_color_page(p)), default=None)
        if last_color is None:
            return None
        for p in replies[last_color + 1:]:
            if p[14:16] == bytes((CHECK_L, CHECK_H)):
                name = next((k for k, v in EFFECTS.items() if v == p[0]), None)
                return {'effect': name, 'rgb': tuple(p[1:4]), 'brightness': p[9],
                        'period': p[10], 'rainbow': bool(p[8])}
        return None

    def start_effect(self):
        """Restart the stored effect (no flash write)."""
        fd = os.open(self.path, os.O_RDWR)
        try:
            pkt = bytearray(64)
            pkt[0], pkt[1] = HEADER, CMD_START_EFFECT
            self._send(fd, pkt)
        finally:
            os.close(fd)

    def ensure_effect(self, effect: str, rgb=(255, 0, 0), brightness: int = MAX_LEVEL,
                      period: int = 8, rainbow: bool = False) -> bool:
        """Write the effect only if the stored one differs (every write goes to flash);
        otherwise just restart it. Returns True if it had to write."""
        want = {'effect': effect, 'rgb': tuple(rgb), 'brightness': max(0, min(MAX_LEVEL, brightness)),
                'period': max(0, min(MAX_LEVEL, period)), 'rainbow': bool(rainbow)}
        try:
            have = self.read_active()
        except OSError:
            have = None
        if have == want:
            self.start_effect()
            return False
        self.set_effect(effect, rgb, brightness, period, random_color=rainbow)
        return True

    def set_effect(self, effect: str, rgb=(255, 0, 0), brightness: int = MAX_LEVEL,
                   period: int = 8, direction: int = 0, random_color: bool = False):
        """period: effect speed, 0 (slowest) .. 15 (fastest), as verified on a K6 (the old
        Sonix spec calls this byte 'periodic control, 0x0F longest cycle', which is wrong
        here)."""
        value = EFFECTS[effect]
        r, g, b = rgb
        brightness = max(0, min(MAX_LEVEL, brightness))
        period = max(0, min(MAX_LEVEL, period))

        def entry(v):
            e = bytearray(16)
            e[0] = v
            e[1:4] = bytes((r, g, b))
            e[8] = int(random_color)
            e[9] = brightness
            e[10] = period
            e[11] = direction
            e[14], e[15] = CHECK_L, CHECK_H
            return e

        fd = os.open(self.path, os.O_RDWR)
        try:
            self._cmd(fd, CMD_CUSTOMIZATION_OFF)
            self._cmd(fd, CMD_EFFECT_PAGE, {8: EFFECT_PAGES})
            for i in range(5):                      # 20 effect entries, 4 per page
                self._send(fd, b''.join(entry(v) for v in TABLE[i * 4:(i + 1) * 4]))
            for _ in range(3):
                self._send(fd, bytes(64))
            colors = bytearray(576)                 # per-key color table (unused here)
            for i in range(0, 576, 4):
                colors[i] = 0x80
            for p in range(9):
                self._send(fd, colors[p * 64:(p + 1) * 64])
            self._send(fd, entry(value))            # the active effect
            status = self._cmd(fd, CMD_END)
            pkt = bytearray(64)
            pkt[0], pkt[1] = HEADER, CMD_START_EFFECT
            self._send(fd, pkt)
            return status
        finally:
            os.close(fd)
