# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 Huy Pham
"""Minimal OpenRGB SDK client (protocol version 5, index-based device IDs).

Only what LED Sync needs: enumerate controllers, switch a controller into its
Direct/Custom mode, and stream LED colors. Spec: OpenRGB Documentation/OpenRGBSDK.md.
"""
from __future__ import annotations

import re
import select
import socket
import struct
import threading
from dataclasses import dataclass, field

MAGIC = b'ORGB'
PROTOCOL_VERSION = 5
MIN_PROTOCOL_VERSION = 3   # brightness fields; OpenRGB 0.7+

REQUEST_CONTROLLER_COUNT = 0
REQUEST_CONTROLLER_DATA = 1
REQUEST_PROTOCOL_VERSION = 40
SET_CLIENT_NAME = 50
DEVICE_LIST_UPDATED = 100
RGBCONTROLLER_RESIZEZONE = 1000
RGBCONTROLLER_UPDATELEDS = 1050
RGBCONTROLLER_UPDATEZONELEDS = 1051
RGBCONTROLLER_SETCUSTOMMODE = 1100
RGBCONTROLLER_UPDATEMODE = 1101

MODE_FLAG_HAS_SPEED = 1 << 0
MODE_FLAG_HAS_BRIGHTNESS = 1 << 4
MODE_FLAG_AUTOMATIC_SAVE = 1 << 9   # every update is written to the device's flash

COLOR_MODE_NONE, COLOR_MODE_PER_LED, COLOR_MODE_SPECIFIC, COLOR_MODE_RANDOM = 0, 1, 2, 3

DEVICE_TYPES = {
    0: 'motherboard', 1: 'dram', 2: 'gpu', 3: 'cooler', 4: 'ledstrip', 5: 'keyboard',
    6: 'mouse', 7: 'mousemat', 8: 'headset', 9: 'headset_stand', 10: 'gamepad',
    11: 'light', 12: 'speaker', 13: 'virtual', 14: 'storage', 15: 'case', 16: 'microphone',
    17: 'accessory', 18: 'keypad',
}


class SDKError(Exception):
    pass


@dataclass
class Mode:
    name: str
    value: int
    flags: int
    speed_min: int
    speed_max: int
    brightness_min: int
    brightness_max: int
    colors_min: int
    colors_max: int
    speed: int
    brightness: int
    direction: int
    color_mode: int
    colors: list[int]


@dataclass
class Zone:
    name: str
    type: int
    leds_min: int
    leds_max: int
    leds_count: int


@dataclass
class Controller:
    index: int
    type: int
    name: str
    vendor: str
    description: str
    version: str
    serial: str
    location: str
    active_mode: int
    modes: list[Mode]
    zones: list[Zone]
    led_names: list[str]
    flags: int = 0

    @property
    def type_name(self) -> str:
        return DEVICE_TYPES.get(self.type, 'unknown')

    @property
    def led_count(self) -> int:
        return len(self.led_names)

    @property
    def key(self) -> str:
        """Identity that survives reboots: hidraw numbers are renumbered at boot, so they
        are dropped; I2C bus/address locations (e.g. two identical RAM sticks) are kept."""
        loc = '' if self.location.startswith('HID:') else self.location
        loc = re.sub(r'\s*\(/dev/[^)]*\)', '', loc)   # /dev/i2c-N is renumbered at boot
        return f'openrgb:{self.name}|{self.serial}|{loc}'


class _Reader:
    def __init__(self, data: bytes):
        self.d = data
        self.p = 0

    def u16(self) -> int:
        v = struct.unpack_from('<H', self.d, self.p)[0]
        self.p += 2
        return v

    def u32(self) -> int:
        v = struct.unpack_from('<I', self.d, self.p)[0]
        self.p += 4
        return v

    def i32(self) -> int:
        v = struct.unpack_from('<i', self.d, self.p)[0]
        self.p += 4
        return v

    def string(self) -> str:
        n = self.u16()
        s = self.d[self.p:self.p + n]
        self.p += n
        return s.rstrip(b'\0').decode('utf-8', 'replace')

    def skip(self, n: int):
        self.p += n


def _parse_mode(r: _Reader, proto: int) -> Mode:
    name = r.string()
    value = r.i32()
    flags, smin, smax = r.u32(), r.u32(), r.u32()
    bmin, bmax = (r.u32(), r.u32()) if proto >= 3 else (0, 0)
    cmin, cmax, speed = r.u32(), r.u32(), r.u32()
    bright = r.u32() if proto >= 3 else 0
    direction, cmode = r.u32(), r.u32()
    ncol = r.u16()
    colors = [r.u32() for _ in range(ncol)]
    return Mode(name, value, flags, smin, smax, bmin, bmax, cmin, cmax, speed, bright,
                direction, cmode, colors)


def _parse_zone(r: _Reader, proto: int) -> Zone:
    name = r.string()
    ztype = r.i32()
    lmin, lmax, lcount = r.u32(), r.u32(), r.u32()
    mlen = r.u16()
    r.skip(mlen)
    if proto >= 4:
        for _ in range(r.u16()):    # segments
            r.string()
            r.skip(4 + 4 + 4)
    if proto >= 5:
        r.u32()                     # zone flags
    return Zone(name, ztype, lmin, lmax, lcount)


def parse_controller(index: int, data: bytes, proto: int = PROTOCOL_VERSION) -> Controller:
    """Parse a controller data block sent for protocol version `proto` (3..5)."""
    r = _Reader(data)
    r.u32()  # data_size
    ctype = r.i32()
    name = r.string()
    vendor = r.string() if proto >= 1 else ''
    desc = r.string()
    version = r.string()
    serial = r.string()
    location = r.string()
    nmodes = r.u16()
    active = r.i32()
    modes = [_parse_mode(r, proto) for _ in range(nmodes)]
    nzones = r.u16()
    zones = [_parse_zone(r, proto) for _ in range(nzones)]
    nleds = r.u16()
    led_names = []
    for _ in range(nleds):
        led_names.append(r.string())
        r.u32()  # led value
    ncolors = r.u16()
    r.skip(4 * ncolors)
    flags = 0
    if proto >= 5:
        for _ in range(r.u16()):    # alternative LED names
            r.string()
        flags = r.u32()
    return Controller(index, ctype, name, vendor, desc, version, serial, location, active,
                      modes, zones, led_names, flags)


def pack_color(rgb: tuple[int, int, int]) -> bytes:
    r, g, b = rgb
    return bytes((r, g, b, 0))


def _pack_string(s: str) -> bytes:
    b = s.encode() + b'\0'
    return struct.pack('<H', len(b)) + b


def pack_mode(m: Mode, proto: int = PROTOCOL_VERSION) -> bytes:
    out = _pack_string(m.name)
    out += struct.pack('<i', m.value)
    out += struct.pack('<3I', m.flags, m.speed_min, m.speed_max)
    if proto >= 3:
        out += struct.pack('<2I', m.brightness_min, m.brightness_max)
    out += struct.pack('<3I', m.colors_min, m.colors_max, m.speed)
    if proto >= 3:
        out += struct.pack('<I', m.brightness)
    out += struct.pack('<2I', m.direction, m.color_mode)
    out += struct.pack('<H', len(m.colors)) + b''.join(struct.pack('<I', c) for c in m.colors)
    return out


class OpenRGBClient:
    """Thread-safe for sends; responses are read synchronously during enumeration only."""

    def __init__(self, host: str = '127.0.0.1', port: int = 6742, name: str = 'LED Sync',
                 timeout: float = 5.0):
        self.host, self.port, self.name, self.timeout = host, port, name, timeout
        self.sock: socket.socket | None = None
        self.lock = threading.Lock()
        self.protocol = 0
        self.list_changed = threading.Event()

    # -- connection -------------------------------------------------------
    def connect(self):
        s = socket.create_connection((self.host, self.port), timeout=self.timeout)
        s.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
        self.sock = s
        self._send(0, REQUEST_PROTOCOL_VERSION, struct.pack('<I', PROTOCOL_VERSION))
        _, pid, data = self._recv_until(REQUEST_PROTOCOL_VERSION)
        self.protocol = min(PROTOCOL_VERSION, struct.unpack('<I', data)[0])
        if self.protocol < MIN_PROTOCOL_VERSION:
            self.close()
            raise SDKError(f'OpenRGB SDK protocol {self.protocol} is too old '
                           f'(need {MIN_PROTOCOL_VERSION}+, OpenRGB 0.7 or later)')
        self._send(0, SET_CLIENT_NAME, self.name.encode() + b'\0')

    def close(self):
        if self.sock:
            try:
                self.sock.close()
            finally:
                self.sock = None

    @property
    def connected(self) -> bool:
        return self.sock is not None

    # -- low level --------------------------------------------------------
    def _send(self, dev: int, pid: int, data: bytes = b''):
        if not self.sock:
            raise SDKError('not connected')
        pkt = MAGIC + struct.pack('<III', dev, pid, len(data)) + data
        with self.lock:
            try:
                self.sock.sendall(pkt)
            except OSError as e:
                self.close()
                raise SDKError(f'send failed: {e}') from e

    def _recv_exact(self, n: int) -> bytes:
        buf = bytearray()
        while len(buf) < n:
            chunk = self.sock.recv(n - len(buf))
            if not chunk:
                self.close()
                raise SDKError('connection closed')
            buf += chunk
        return bytes(buf)

    def _recv_packet(self):
        hdr = self._recv_exact(16)
        if hdr[:4] != MAGIC:
            raise SDKError('bad magic')
        dev, pid, size = struct.unpack('<III', hdr[4:])
        return dev, pid, self._recv_exact(size) if size else b''

    def _recv_until(self, want: int):
        while True:
            dev, pid, data = self._recv_packet()
            if pid == DEVICE_LIST_UPDATED:
                self.list_changed.set()
                continue
            if pid == want:
                return dev, pid, data

    def drain(self):
        """Consume pending server notifications without blocking."""
        # Never toggle blocking mode here: writer threads share this socket.
        try:
            while self.sock and select.select([self.sock], [], [], 0)[0]:
                _, pid, _ = self._recv_packet()
                if pid == DEVICE_LIST_UPDATED:
                    self.list_changed.set()
        except (OSError, SDKError):
            self.close()

    # -- API --------------------------------------------------------------
    def controllers(self) -> list[Controller]:
        self.list_changed.clear()
        self._send(0, REQUEST_CONTROLLER_COUNT)
        _, _, data = self._recv_until(REQUEST_CONTROLLER_COUNT)
        count = struct.unpack_from('<I', data)[0]
        out = []
        for i in range(count):
            self._send(i, REQUEST_CONTROLLER_DATA, struct.pack('<I', self.protocol))
            _, _, data = self._recv_until(REQUEST_CONTROLLER_DATA)
            out.append(parse_controller(i, data, self.protocol))
        return out

    def resize_zone(self, dev: int, zone_idx: int, size: int):
        self._send(dev, RGBCONTROLLER_RESIZEZONE, struct.pack('<ii', zone_idx, size))

    def set_custom_mode(self, dev: int):
        self._send(dev, RGBCONTROLLER_SETCUSTOMMODE)

    def update_mode(self, dev: int, mode_idx: int, mode: Mode):
        body = struct.pack('<i', mode_idx) + pack_mode(mode, self.protocol)
        self._send(dev, RGBCONTROLLER_UPDATEMODE, struct.pack('<I', len(body) + 4) + body)

    def update_leds(self, dev: int, colors: list[tuple[int, int, int]]):
        body = struct.pack('<H', len(colors)) + b''.join(pack_color(c) for c in colors)
        self._send(dev, RGBCONTROLLER_UPDATELEDS, struct.pack('<I', len(body) + 4) + body)
