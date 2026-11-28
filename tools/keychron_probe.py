#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 Huy Pham
"""Probe the Keychron K6 (Sonix, stock firmware) HID feature-report protocol.

Packet format follows OpenRGB's KeychronKeyboardController: 64-byte feature reports,
report id 0, byte0 = 0x04 header, byte1 = command.

Commands:
  info                 GET_BASIC_INFO (0x05), read-only
  sync-test RRGGBB     experimental: F1 init, F2 start, 9 color packets, (no F3)
  sync-stop            F3 stop
  stream RRGGBB        real-time stream (op 0x20, as used for Sonix AULA F108 Pro):
                       04 20 [8]=count, 8 x 64-byte pages of [idx R G B] x 16, then 04 02
"""
import fcntl
import glob
import os
import sys
import time

HEADER = 0x04


def _ioc(direction, nr, size):
    return (direction << 30) | (size << 16) | (ord('H') << 8) | nr


def HIDIOCSFEATURE(n):
    return _ioc(3, 0x06, n)


def HIDIOCGFEATURE(n):
    return _ioc(3, 0x07, n)


def find_dev():
    for h in sorted(glob.glob('/sys/class/hidraw/hidraw*')):
        try:
            ue = open(os.path.join(h, 'device', 'uevent')).read()
        except OSError:
            continue
        if '05AC:0000024F' in ue and 'input0' in ue:
            return '/dev/' + os.path.basename(h)
    sys.exit('Keychron K6 (05ac:024f input0) not found')


class K6:
    def __init__(self):
        self.fd = os.open(find_dev(), os.O_RDWR)

    def send(self, data):
        buf = bytearray(65)
        buf[1:1 + len(data)] = bytes(data)
        fcntl.ioctl(self.fd, HIDIOCSFEATURE(65), buf)
        time.sleep(0.01)

    def read(self):
        buf = bytearray(65)
        fcntl.ioctl(self.fd, HIDIOCGFEATURE(65), buf)
        time.sleep(0.01)
        return bytes(buf[1:])

    def cmd(self, c, extra=None):
        pkt = [HEADER, c] + ([0] * 62)
        for i, b in (extra or {}).items():
            pkt[i] = b
        self.send(pkt)


def hexdump(b):
    return ' '.join(f'{x:02x}' for x in b)


def color_packets(rgb, n_leds=126):
    """576-byte buffer: 4 bytes per LED slot [0x80, R, G, B], sent as 9 x 64-byte packets."""
    buf = bytearray(576)
    for i in range(0, 576, 4):
        buf[i] = 0x80
    r, g, b = rgb
    for slot in range(min(n_leds, 144)):
        buf[slot * 4 + 1:slot * 4 + 4] = bytes((r, g, b))
    return [buf[p * 64:(p + 1) * 64] for p in range(9)]


if __name__ == '__main__':
    k = K6()
    a = sys.argv[1:] or ['info']
    if a[0] == 'info':
        k.cmd(0x05)
        print('basic info:', hexdump(k.read()))
    elif a[0] == 'sync-test':
        h = a[1] if len(a) > 1 else '00ff00'
        rgb = tuple(int(h[i:i + 2], 16) for i in (0, 2, 4))
        k.cmd(0xF1)
        print('after F1:', hexdump(k.read()[:16]))
        k.cmd(0xF2)
        print('after F2:', hexdump(k.read()[:16]))
        for p in color_packets(rgb):
            k.send(p)
        print('sent 9 color packets')
    elif a[0] == 'stream':
        h = a[1] if len(a) > 1 else '00ff00'
        rgb = tuple(int(h[i:i + 2], 16) for i in (0, 2, 4))
        data = bytearray()
        for idx in range(128):
            data += bytes((idx,) + rgb)
        k.cmd(0x20, {8: 0x08})
        print('after 20:', hexdump(k.read()[:16]))
        for p in range(8):
            k.send(data[p * 64:(p + 1) * 64])
        k.cmd(0x02)
        print('after 02:', hexdump(k.read()[:16]))
    elif a[0] == 'sync-stop':
        k.cmd(0xF3)
        print('after F3:', hexdump(k.read()[:16]))
