# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 Huy Pham
"""Gigabyte RGB Fusion 2 "Blackwell" GPU LED controller over raw I2C.

Used for the Radeon RX 9070 XT GAMING OC, which OpenRGB 1.1 cannot drive correctly.
Packet layout (64 bytes) from OpenRGB GigabyteRGBFusion2BlackwellGPUController.cpp:
    [reg, 0x01, mode, speed, brightness, R, G, B, 0x00, zone, ncolors, ...]
reg 0x12 = effect/mode register (rate limited by the MCU to ~9 updates/s)
reg 0x16 = "intelligent"/direct color register (fast updates, mode 0)
"""
from __future__ import annotations

import ctypes
import fcntl
import glob
import os

I2C_RDWR = 0x0707
REG_MODE = 0x12
REG_DIRECT = 0x16
MODE_DIRECT = 0x00
MODE_STATIC = 0x01
MODE_COLOR_CYCLE = 0x05
BRIGHTNESS_MAX = 10


class _Msg(ctypes.Structure):
    _fields_ = [('addr', ctypes.c_uint16), ('flags', ctypes.c_uint16),
                ('len', ctypes.c_uint16), ('buf', ctypes.POINTER(ctypes.c_uint8))]


class _RdwrData(ctypes.Structure):
    _fields_ = [('msgs', ctypes.POINTER(_Msg)), ('nmsgs', ctypes.c_uint32)]


def find_bus(name: str = 'AMDGPU DM i2c OEM bus') -> str | None:
    for d in sorted(glob.glob('/sys/bus/i2c/devices/i2c-*')):
        try:
            with open(os.path.join(d, 'name')) as f:
                if name in f.read():
                    return '/dev/' + os.path.basename(d)
        except OSError:
            pass
    return None


def pci_subsystem() -> str | None:
    """Return 'vendor:device subsys_vendor:subsys_device' of the first AMD GPU, lowercase hex."""
    for card in sorted(glob.glob('/sys/class/drm/card[0-9]')):
        dev = os.path.join(card, 'device')
        try:
            vals = [open(os.path.join(dev, f)).read().strip().replace('0x', '')
                    for f in ('vendor', 'device', 'subsystem_vendor', 'subsystem_device')]
        except OSError:
            continue
        if vals[0] == '1002':
            return f'{vals[0]}:{vals[1]} {vals[2]}:{vals[3]}'
    return None


class FusionGPU:
    """Low-level writer. Keeps the bus fd open for fast repeated writes."""

    def __init__(self, bus: str, addr: int = 0x75):
        self.bus, self.addr = bus, addr
        self.fd = os.open(bus, os.O_RDWR)
        self._buf = (ctypes.c_uint8 * 64)()
        self._msg = _Msg(addr, 0, 64, self._buf)
        self._data = _RdwrData(ctypes.pointer(self._msg), 1)

    def close(self):
        if self.fd is not None:
            os.close(self.fd)
            self.fd = None

    def _write(self, pkt: list[int]):
        ctypes.memset(self._buf, 0, 64)
        for i, b in enumerate(pkt):
            self._buf[i] = b
        fcntl.ioctl(self.fd, I2C_RDWR, self._data)

    def set_direct(self, rgb: tuple[int, int, int], zones=(2,)):
        r, g, b = rgb
        for z in zones:
            self._write([REG_DIRECT, 0x01, MODE_DIRECT, 0x00, BRIGHTNESS_MAX, r, g, b, 0x00, z, 0x00])

    def set_mode(self, mode: int, rgb=(255, 0, 0), speed: int = 1,
                 brightness: int = BRIGHTNESS_MAX, zones=(0, 1, 2, 3)):
        r, g, b = rgb
        for z in zones:
            self._write([REG_MODE, 0x01, mode, speed, brightness, r, g, b, 0x00, z, 0x00])
