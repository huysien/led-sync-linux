# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 Huy Pham
"""Turn the lights off before the machine powers off or sleeps (systemd-logind).

Motherboard ARGB headers keep 5 V standby power when the PC is off, and the
controller keeps showing whatever it last got, so without this the fans stay lit
(frozen on the last streamed color) all night. logind announces shutdown and sleep
with PrepareForShutdown/PrepareForSleep(true); a "delay" inhibitor lock makes it wait
(up to InhibitDelayMaxSec, 5 s by default) until we release it.
"""
from __future__ import annotations

import logging
import os

from gi.repository import Gio, GLib

log = logging.getLogger(__name__)

BUS = 'org.freedesktop.login1'
PATH = '/org/freedesktop/login1'
IFACE = 'org.freedesktop.login1.Manager'


class PowerWatcher:
    """Calls on_down() before shutdown/sleep and on_up() after resume (or a cancelled
    shutdown). Both run on the GLib main loop."""

    def __init__(self, on_down, on_up):
        self.on_down, self.on_up = on_down, on_up
        self.conn: Gio.DBusConnection | None = None
        self.fd = -1
        self._subs = []

    def start(self):
        try:
            self.conn = Gio.bus_get_sync(Gio.BusType.SYSTEM, None)
        except GLib.Error as e:
            log.warning('no system bus, LEDs stay on at shutdown (%s)', e.message)
            return
        for signal in ('PrepareForShutdown', 'PrepareForSleep'):
            self._subs.append(self.conn.signal_subscribe(
                BUS, IFACE, signal, PATH, None, Gio.DBusSignalFlags.NONE, self._on_signal, signal))
        self._take_lock()

    def stop(self):
        if self.conn:
            for sid in self._subs:
                self.conn.signal_unsubscribe(sid)
        self._release_lock()

    def _take_lock(self):
        if self.fd >= 0 or self.conn is None:
            return
        try:
            res, fds = self.conn.call_with_unix_fd_list_sync(
                BUS, PATH, IFACE, 'Inhibit',
                GLib.Variant('(ssss)', ('shutdown:sleep', 'LED Sync',
                                        'Turning off the motherboard LEDs', 'delay')),
                GLib.VariantType.new('(h)'), Gio.DBusCallFlags.NONE, -1, None, None)
            self.fd = fds.get(res.unpack()[0])
        except GLib.Error as e:
            log.warning('could not take a logind inhibitor lock (%s)', e.message)

    def _release_lock(self):
        if self.fd >= 0:
            os.close(self.fd)
            self.fd = -1

    def _on_signal(self, conn, sender, path, iface, signal, params, kind):
        going_down = params.unpack()[0]
        if going_down:
            log.info('%s: turning the lights off', signal)
            try:
                self.on_down()
            finally:
                self._release_lock()      # let the shutdown/sleep proceed
        else:
            log.info('%s finished: lights back on', signal)
            self._take_lock()
            self.on_up()
