# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 Huy Pham
"""System tray icon via StatusNotifierItem + com.canonical.dbusmenu over D-Bus.

GTK4 has no tray API, and libappindicator is GTK3-only, so this speaks the protocol
directly with Gio. Works with GNOME's "AppIndicator and KStatusNotifierItem" extension
(enabled by default on Ubuntu) and with KDE.
"""
from __future__ import annotations

import logging
import os

from gi.repository import Gio, GLib

log = logging.getLogger(__name__)

SNI_XML = """
<node>
  <interface name="org.kde.StatusNotifierItem">
    <property name="Category" type="s" access="read"/>
    <property name="Id" type="s" access="read"/>
    <property name="Title" type="s" access="read"/>
    <property name="Status" type="s" access="read"/>
    <property name="IconName" type="s" access="read"/>
    <property name="IconThemePath" type="s" access="read"/>
    <property name="IconPixmap" type="a(iiay)" access="read"/>
    <property name="OverlayIconName" type="s" access="read"/>
    <property name="OverlayIconPixmap" type="a(iiay)" access="read"/>
    <property name="AttentionIconName" type="s" access="read"/>
    <property name="AttentionIconPixmap" type="a(iiay)" access="read"/>
    <property name="AttentionMovieName" type="s" access="read"/>
    <property name="WindowId" type="i" access="read"/>
    <property name="ToolTip" type="(sa(iiay)ss)" access="read"/>
    <property name="ItemIsMenu" type="b" access="read"/>
    <property name="Menu" type="o" access="read"/>
    <method name="Activate"><arg name="x" type="i" direction="in"/><arg name="y" type="i" direction="in"/></method>
    <method name="SecondaryActivate"><arg name="x" type="i" direction="in"/><arg name="y" type="i" direction="in"/></method>
    <method name="ContextMenu"><arg name="x" type="i" direction="in"/><arg name="y" type="i" direction="in"/></method>
    <method name="Scroll"><arg name="delta" type="i" direction="in"/><arg name="orientation" type="s" direction="in"/></method>
    <signal name="NewIcon"/>
    <signal name="NewToolTip"/>
    <signal name="NewStatus"><arg name="status" type="s"/></signal>
  </interface>
</node>
"""

MENU_XML = """
<node>
  <interface name="com.canonical.dbusmenu">
    <property name="Version" type="u" access="read"/>
    <property name="TextDirection" type="s" access="read"/>
    <property name="Status" type="s" access="read"/>
    <property name="IconThemePath" type="as" access="read"/>
    <method name="GetLayout">
      <arg type="i" name="parentId" direction="in"/>
      <arg type="i" name="recursionDepth" direction="in"/>
      <arg type="as" name="propertyNames" direction="in"/>
      <arg type="u" name="revision" direction="out"/>
      <arg type="(ia{sv}av)" name="layout" direction="out"/>
    </method>
    <method name="GetGroupProperties">
      <arg type="ai" name="ids" direction="in"/>
      <arg type="as" name="propertyNames" direction="in"/>
      <arg type="a(ia{sv})" name="properties" direction="out"/>
    </method>
    <method name="GetProperty">
      <arg type="i" name="id" direction="in"/>
      <arg type="s" name="name" direction="in"/>
      <arg type="v" name="value" direction="out"/>
    </method>
    <method name="Event">
      <arg type="i" name="id" direction="in"/>
      <arg type="s" name="eventId" direction="in"/>
      <arg type="v" name="data" direction="in"/>
      <arg type="u" name="timestamp" direction="in"/>
    </method>
    <method name="EventGroup">
      <arg type="a(isvu)" name="events" direction="in"/>
      <arg type="ai" name="idErrors" direction="out"/>
    </method>
    <method name="AboutToShow">
      <arg type="i" name="id" direction="in"/>
      <arg type="b" name="needUpdate" direction="out"/>
    </method>
    <method name="AboutToShowGroup">
      <arg type="ai" name="ids" direction="in"/>
      <arg type="ai" name="updatesNeeded" direction="out"/>
      <arg type="ai" name="idErrors" direction="out"/>
    </method>
    <signal name="LayoutUpdated"><arg type="u" name="revision"/><arg type="i" name="parent"/></signal>
    <signal name="ItemsPropertiesUpdated">
      <arg type="a(ia{sv})" name="updatedProps"/>
      <arg type="a(ias)" name="removedProps"/>
    </signal>
  </interface>
</node>
"""

ITEM_PATH = '/StatusNotifierItem'


def _once(cb):
    """Run cb on the main loop exactly once (idle_add repeats on truthy returns)."""
    GLib.idle_add(lambda: (cb(), False)[1])

MENU_PATH = '/LedSyncMenu'


class TrayIcon:
    """items: list of (label, callback) or None for a separator.
    A label may be a callable returning the current text (re-read on refresh())."""

    def __init__(self, app_id: str, title: str, icon_name: str, on_activate, items):
        self.app_id, self.title, self.icon_name = app_id, title, icon_name
        self.on_activate = on_activate
        self.items = items
        self.revision = 1
        self.conn: Gio.DBusConnection | None = None
        self.bus_name = f'org.kde.StatusNotifierItem-{os.getpid()}-1'
        self._reg_ids = []
        self._owner_id = 0
        self._watch_id = 0

    # ------------------------------------------------------------ lifecycle
    def start(self):
        self.conn = Gio.bus_get_sync(Gio.BusType.SESSION, None)
        sni = Gio.DBusNodeInfo.new_for_xml(SNI_XML).interfaces[0]
        menu = Gio.DBusNodeInfo.new_for_xml(MENU_XML).interfaces[0]
        self._reg_ids.append(self.conn.register_object(
            ITEM_PATH, sni, self._sni_call, self._sni_prop, None))
        self._reg_ids.append(self.conn.register_object(
            MENU_PATH, menu, self._menu_call, self._menu_prop, None))
        self._name_ok = False
        self._watcher_up = False

        def acquired(*_):
            self._name_ok = True
            if self._watcher_up:
                self._register()

        def watcher_appeared(*_):
            # Also fires again if GNOME Shell restarts: re-register then.
            self._watcher_up = True
            if self._name_ok:
                self._register()

        def watcher_vanished(*_):
            self._watcher_up = False

        self._owner_id = Gio.bus_own_name_on_connection(
            self.conn, self.bus_name, Gio.BusNameOwnerFlags.NONE, acquired, None)
        self._watch_id = Gio.bus_watch_name_on_connection(
            self.conn, 'org.kde.StatusNotifierWatcher', Gio.BusNameWatcherFlags.NONE,
            watcher_appeared, watcher_vanished)

    def stop(self):
        if not self.conn:
            return
        for rid in self._reg_ids:
            self.conn.unregister_object(rid)
        if self._owner_id:
            Gio.bus_unown_name(self._owner_id)
        if self._watch_id:
            Gio.bus_unwatch_name(self._watch_id)
        self.conn = None

    def _register(self):
        self.conn.call('org.kde.StatusNotifierWatcher', '/StatusNotifierWatcher',
                       'org.kde.StatusNotifierWatcher', 'RegisterStatusNotifierItem',
                       GLib.Variant('(s)', (self.bus_name,)), None,
                       Gio.DBusCallFlags.NONE, -1, None, self._registered)

    def _registered(self, conn, res):
        try:
            conn.call_finish(res)
        except GLib.Error as e:
            log.warning('tray registration failed: %s', e.message)

    def refresh(self):
        """Labels changed: tell the host to re-read the menu."""
        if not self.conn:
            return
        self.revision += 1
        self.conn.emit_signal(None, MENU_PATH, 'com.canonical.dbusmenu', 'LayoutUpdated',
                              GLib.Variant('(ui)', (self.revision, 0)))

    # --------------------------------------------------------- SNI object
    def _sni_prop(self, conn, sender, path, iface, prop):
        return {
            'Category': GLib.Variant('s', 'Hardware'),
            'Id': GLib.Variant('s', self.app_id),
            'Title': GLib.Variant('s', self.title),
            'Status': GLib.Variant('s', 'Active'),
            'IconName': GLib.Variant('s', self.icon_name),
            'IconThemePath': GLib.Variant('s', ''),
            # Unused optional properties: answer with empty values rather than errors.
            'IconPixmap': GLib.Variant('a(iiay)', []),
            'OverlayIconName': GLib.Variant('s', ''),
            'OverlayIconPixmap': GLib.Variant('a(iiay)', []),
            'AttentionIconName': GLib.Variant('s', ''),
            'AttentionIconPixmap': GLib.Variant('a(iiay)', []),
            'AttentionMovieName': GLib.Variant('s', ''),
            'WindowId': GLib.Variant('i', 0),
            'ToolTip': GLib.Variant('(sa(iiay)ss)', (self.icon_name, [], self.title, '')),
            'ItemIsMenu': GLib.Variant('b', False),
            'Menu': GLib.Variant('o', MENU_PATH),
        }.get(prop)

    def _sni_call(self, conn, sender, path, iface, method, params, invocation):
        if method in ('Activate', 'SecondaryActivate'):
            _once(self.on_activate)
        invocation.return_value(None)

    # --------------------------------------------------------- menu object
    def _label(self, i: int) -> str:
        label = self.items[i][0]
        return label() if callable(label) else label

    def _item_props(self, i: int) -> dict:
        if self.items[i] is None:
            return {'type': GLib.Variant('s', 'separator')}
        return {'label': GLib.Variant('s', self._label(i)),
                'enabled': GLib.Variant('b', True), 'visible': GLib.Variant('b', True)}

    def _layout(self):
        children = [GLib.Variant('(ia{sv}av)', (i + 1, self._item_props(i), []))
                    for i in range(len(self.items))]
        return (0, {'children-display': GLib.Variant('s', 'submenu')}, children)

    def _menu_prop(self, conn, sender, path, iface, prop):
        return {
            'Version': GLib.Variant('u', 3),
            'TextDirection': GLib.Variant('s', 'ltr'),
            'Status': GLib.Variant('s', 'normal'),
            'IconThemePath': GLib.Variant('as', []),
        }.get(prop)

    def _menu_call(self, conn, sender, path, iface, method, params, invocation):
        args = params.unpack()
        if method == 'GetLayout':
            invocation.return_value(GLib.Variant('(u(ia{sv}av))', (self.revision, self._layout())))
        elif method == 'GetGroupProperties':
            ids = args[0] or list(range(1, len(self.items) + 1))
            out = [(i, self._item_props(i - 1)) for i in ids if 1 <= i <= len(self.items)]
            invocation.return_value(GLib.Variant('(a(ia{sv}))', (out,)))
        elif method == 'GetProperty':
            i, name = args
            props = self._item_props(i - 1) if 1 <= i <= len(self.items) else {}
            invocation.return_value(GLib.Variant('(v)', (props.get(name, GLib.Variant('s', '')),)))
        elif method == 'Event':
            i, event = args[0], args[1]
            if event == 'clicked' and 1 <= i <= len(self.items) and self.items[i - 1]:
                _once(self.items[i - 1][1])
            invocation.return_value(None)
        elif method == 'EventGroup':
            for i, event, _data, _ts in args[0]:
                if event == 'clicked' and 1 <= i <= len(self.items) and self.items[i - 1]:
                    _once(self.items[i - 1][1])
            invocation.return_value(GLib.Variant('(ai)', ([],)))
        elif method == 'AboutToShow':
            invocation.return_value(GLib.Variant('(b)', (False,)))
        elif method == 'AboutToShowGroup':
            invocation.return_value(GLib.Variant('(aiai)', ([], [])))
        else:
            invocation.return_value(None)
