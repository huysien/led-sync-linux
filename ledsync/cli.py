# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 Huy Pham
"""`led-sync on | off | status`: switch every LED on or off from a terminal (e.g. over SSH,
so the lights don't burn all day in an empty room).

If LED Sync is running in the desktop session, the command goes to it over D-Bus (its
stateful `lights` action, exported on org.gtk.Actions). Otherwise it does the job itself:
start the engine, wait until every device has been set, and quit. Either way the choice is
saved, so LED Sync starting later (or after a resume) keeps the lights off.
"""
from __future__ import annotations

import logging
import os
import time

from gi.repository import Gio, GLib

from . import i18n
from .config import Config
from .i18n import _

log = logging.getLogger(__name__)

APP_ID = 'com.huypham.ledsync'
OBJECT_PATH = '/' + APP_ID.replace('.', '/')
WAIT_SECONDS = 60     # OpenRGB can take ~15 s to detect devices after it starts


def lights_command(command: str) -> int:
    cfg = Config.load()
    i18n.set_language(cfg.language)
    conn = _session_bus()
    running = conn is not None and _app_running(conn)
    if command == 'status':
        if running:
            try:
                on = _remote_state(conn)
            except GLib.Error:
                on = cfg.lights_enabled
        else:
            on = cfg.lights_enabled
        print(_('Lights: on') if on else _('Lights: off'))
        if not running:
            print(_('(LED Sync is not running)'))
        return 0

    enabled = command == 'on'
    if running:
        try:
            _remote_set(conn, enabled)
        except GLib.Error as e:
            print(_('The running LED Sync does not support this command; restart it '
                    'or update it ({error}).').format(error=e.message))
            return 1
        print(_('Lights on') if enabled else _('Lights off'))
        return 0
    return _headless(cfg, enabled)


# --------------------------------------------------------------------- D-Bus
def _session_bus() -> Gio.DBusConnection | None:
    # Over SSH there is usually no DBUS_SESSION_BUS_ADDRESS, but the desktop session's
    # bus (systemd user instance) is still there for the same user.
    if not os.environ.get('DBUS_SESSION_BUS_ADDRESS'):
        path = f'/run/user/{os.getuid()}/bus'
        if not os.path.exists(path):
            return None
        os.environ['DBUS_SESSION_BUS_ADDRESS'] = f'unix:path={path}'
    try:
        return Gio.bus_get_sync(Gio.BusType.SESSION, None)
    except GLib.Error as e:
        log.info('no session bus (%s)', e.message)
        return None


def _call(conn, iface, method, params, reply_type):
    return conn.call_sync(APP_ID if iface == 'org.gtk.Actions' else 'org.freedesktop.DBus',
                          OBJECT_PATH if iface == 'org.gtk.Actions' else '/org/freedesktop/DBus',
                          iface, method, params, GLib.VariantType.new(reply_type),
                          Gio.DBusCallFlags.NONE, 5000, None).unpack()


def _app_running(conn) -> bool:
    try:
        return _call(conn, 'org.freedesktop.DBus', 'NameHasOwner',
                     GLib.Variant('(s)', (APP_ID,)), '(b)')[0]
    except GLib.Error:
        return False


def _remote_state(conn) -> bool:
    _enabled, _ptype, state = _call(conn, 'org.gtk.Actions', 'Describe',
                                    GLib.Variant('(s)', ('lights',)), '((bgav))')[0]
    return bool(state[0])


def _remote_set(conn, enabled: bool):
    _call(conn, 'org.gtk.Actions', 'SetState',
          GLib.Variant('(sva{sv})', ('lights', GLib.Variant('b', enabled), {})), '()')


# ------------------------------------------------------------------ headless
def _headless(cfg: Config, enabled: bool) -> int:
    from .engine import Engine

    cfg.lights_enabled = enabled
    cfg.save()
    print(_('LED Sync is not running: setting the devices directly…'), flush=True)
    eng = Engine(cfg)
    eng.start()
    deadline = time.monotonic() + WAIT_SECONDS
    settled_since = None
    try:
        while time.monotonic() < deadline:
            time.sleep(0.5)
            ready = (eng.devices and eng.settled() and
                     (eng.openrgb_connected or eng.openrgb is None))
            if not ready:
                settled_since = None
            elif settled_since is None:
                settled_since = time.monotonic()
            elif time.monotonic() - settled_since >= 1.5:   # no late arrivals
                break
        else:
            print(_('Timed out waiting for some devices ({status}).').format(status=eng.status))
    finally:
        names = [d.name.strip() for d in eng.devices]
        # On: streamed devices are left on their built-in effect. Off: built-in 'Off', or
        # a held black frame for devices without one.
        eng.stop()
        eng.stop_own_server()
    for n in names:
        print(f'  {n}')
    print(_('Lights on') if enabled else _('Lights off'))
    if enabled:
        print(_('Devices run their built-in effects; start LED Sync to stream again.'))
    return 0
