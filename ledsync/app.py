# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 Huy Pham
"""GTK4/libadwaita UI + tray icon around the engine.

Layout: a sidebar ("Sync", streamable devices, built-in-only devices) and one settings
page per entry. Every device has its own effect, used whenever it isn't following Sync.
"""
from __future__ import annotations

import logging
import os
import signal
import sys
import threading
import time

import gi

gi.require_version('Gtk', '4.0')
gi.require_version('Adw', '1')
from gi.repository import Adw, Gdk, Gio, GLib, Graphene, Gtk  # noqa: E402

from . import VERSION  # noqa: E402
from . import i18n, openrgb_runtime, update as upd  # noqa: E402
from .power import PowerWatcher  # noqa: E402
from .i18n import _  # noqa: E402
from .config import MODE_HARDWARE, MODE_SOFTWARE, Config, HardwareParams  # noqa: E402
from .devices import TYPE_LABELS, Device, OpenRGBDevice  # noqa: E402
from .effects import (EFFECTS, EFFECTS_BY_ID, EffectParams, render_spatial,  # noqa: E402
                      render_uniform)
from .engine import DEFAULT_ZONE_LEDS, STREAM_SYNC, Engine  # noqa: E402
from .tray import TrayIcon  # noqa: E402

log = logging.getLogger(__name__)
APP_ID = 'com.huypham.ledsync'
MAX_COLORS = 4
DEFAULT_COLORS = ['#ff0000', '#0000ff', '#00ff00', '#ffffff']


def _rgba(hexstr: str) -> Gdk.RGBA:
    c = Gdk.RGBA()
    c.parse(hexstr)
    return c


def _hex(rgba: Gdk.RGBA) -> str:
    return '#%02x%02x%02x' % (round(rgba.red * 255), round(rgba.green * 255), round(rgba.blue * 255))


class Preview(Gtk.Widget):
    """Live color strip drawn with GtkSnapshot (no cairo dependency).
    The tick callback only runs while the widget is mapped (visible)."""

    def __init__(self, render):
        super().__init__(hexpand=True, height_request=36)
        self.render = render  # () -> list of (r, g, b)
        self.add_tick_callback(lambda w, clock: (w.queue_draw(), GLib.SOURCE_CONTINUE)[1])

    def do_snapshot(self, snap):
        w, h = self.get_width(), self.get_height()
        cols = self.render()
        n = len(cols)
        c = Gdk.RGBA()
        for i, (r, g, b) in enumerate(cols):
            c.red, c.green, c.blue, c.alpha = r / 255, g / 255, b / 255, 1.0
            snap.append_color(c, Graphene.Rect().init(w * i / n, 0, w / n + 1, h))


def scale_row(title, lo, hi, value, cb) -> Adw.ActionRow:
    row = Adw.ActionRow(title=title)
    scale = Gtk.Scale.new_with_range(Gtk.Orientation.HORIZONTAL, lo, hi, 1)
    scale.set_value(value)
    scale.set_hexpand(True)
    scale.set_draw_value(True)
    scale.set_value_pos(Gtk.PositionType.RIGHT)
    scale.set_size_request(240, -1)
    scale.connect('value-changed', lambda s: cb(int(s.get_value())))
    row.add_suffix(scale)
    row.scale = scale
    return row


def color_row(title, value, cb) -> Adw.ActionRow:
    btn = Gtk.ColorDialogButton(dialog=Gtk.ColorDialog(with_alpha=False), valign=Gtk.Align.CENTER)
    btn.set_rgba(_rgba(value))
    btn.connect('notify::rgba', lambda b, _: cb(_hex(b.get_rgba())))
    row = Adw.ActionRow(title=title)
    row.add_suffix(btn)
    row.button = btn
    return row


class SoftwareEffectEditor(Adw.PreferencesGroup):
    """Edits an EffectParams in place (LED Sync's own effects)."""

    def __init__(self, params: EffectParams, engine: Engine, on_change, title=None,
                 description=None, sync=False):
        super().__init__(title=_('Effect') if title is None else title, description=description)
        self.sync = sync
        self._loading = False
        self.p = params
        self.engine = engine
        self.on_change = on_change

        frame = Gtk.Frame(child=Preview(self._preview), margin_top=6, margin_bottom=6)
        frame.add_css_class('card')
        self.add(frame)
        ids = [e.id for e in EFFECTS]
        self.effect_row = Adw.ComboRow(title=_('Effect'),
                                       model=Gtk.StringList.new([_(e.label) for e in EFFECTS]))
        self.effect_row.set_selected(ids.index(params.effect) if params.effect in ids else 0)
        self.effect_row.connect('notify::selected', self._on_effect)
        self.add(self.effect_row)

        self.ncolors = Adw.SpinRow.new_with_range(2, MAX_COLORS, 1)
        self.ncolors.set_title(_('Number of colors'))
        self.ncolors.set_value(max(2, min(MAX_COLORS, len(params.colors))))
        self.ncolors.connect('notify::value', lambda *_: self._on_colors())
        self.add(self.ncolors)

        self.color_rows = []
        for i in range(MAX_COLORS):
            v = params.colors[i] if i < len(params.colors) else DEFAULT_COLORS[i]
            row = color_row(_('Color {n}').format(n=i + 1), v, lambda _v: self._on_colors())
            self.add(row)
            self.color_rows.append(row)

        self.speed_row = scale_row(_('Speed'), 1, 100, params.speed, self._set('speed'))
        self.add(self.speed_row)
        self.wave_row = Adw.SpinRow.new_with_range(4, 120, 1)
        self.wave_row.set_title(_('Wave length (LEDs)'))
        self.wave_row.set_subtitle(_('LEDs for one full rainbow; about one fan is 8–24'))
        self.wave_row.set_value(params.wave_size)
        self.wave_row.connect('notify::value',
                              lambda r, _p: self._set('wave_size')(int(r.get_value())))
        self.add(self.wave_row)
        self.native_row = Adw.ActionRow(
            title=_('Uses each device’s own built-in effect'),
            subtitle=_('Every device draws this effect itself, along its real LED layout, at '
                       'its own speed (most devices don’t accept a speed for it). Brightness '
                       'applies to all of them; the preview is only an approximation.'))
        self.native_row.add_prefix(Gtk.Image(icon_name='dialog-information-symbolic'))
        self.add(self.native_row)
        self.bright_row = scale_row(_('Brightness'), 0, 100, params.brightness,
                                    self._set('brightness'))
        self.add(self.bright_row)
        self._update_visibility()

    def _set(self, attr):
        def cb(v):
            if self._loading:
                return
            setattr(self.p, attr, v)
            self.on_change()
        return cb

    def load(self, src: EffectParams):
        """Show (and store) `src`'s values without treating it as a user edit."""
        self._loading = True
        try:
            self.p.effect, self.p.colors = src.effect, list(src.colors)
            self.p.speed, self.p.brightness, self.p.wave_size = src.speed, src.brightness, src.wave_size
            ids = [e.id for e in EFFECTS]
            if src.effect in ids:
                self.effect_row.set_selected(ids.index(src.effect))
            self.ncolors.set_value(max(2, min(MAX_COLORS, len(src.colors))))
            for row, c in zip(self.color_rows, src.colors):
                row.button.set_rgba(_rgba(c))
            self.speed_row.scale.set_value(src.speed)
            self.bright_row.scale.set_value(src.brightness)
            self.wave_row.set_value(src.wave_size)
        finally:
            self._loading = False
        self._update_visibility()

    def _preview(self):
        t = time.monotonic() - self.engine._epoch
        info = EFFECTS_BY_ID.get(self.p.effect)
        if info and info.spatial:
            return render_spatial(self.p, t, list(range(48)))
        return [render_uniform(self.p, t)]

    def _info(self):
        return EFFECTS_BY_ID.get(self.p.effect, EFFECTS[0])

    def _update_visibility(self):
        info = self._info()
        multi = info.n_colors > 1
        self.ncolors.set_visible(multi)
        shown = int(self.ncolors.get_value()) if multi else info.n_colors
        for i, row in enumerate(self.color_rows):
            row.set_visible(i < shown)
        native = self.sync and info.native
        self.speed_row.set_visible(info.uses_speed and not native)
        self.wave_row.set_visible(info.spatial and not native)
        self.native_row.set_visible(native)

    def _on_effect(self, row, _):
        if self._loading:
            return
        self.p.effect = EFFECTS[row.get_selected()].id
        self._on_colors()

    def _on_colors(self):
        if self._loading:
            return
        info = self._info()
        n = int(self.ncolors.get_value()) if info.n_colors > 1 else max(1, info.n_colors)
        self.p.colors = [_hex(r.button.get_rgba()) for r in self.color_rows[:n]]
        self._update_visibility()
        self.on_change()


class HardwareEffectEditor(Adw.PreferencesGroup):
    """Edits HardwareParams for one device, using that device's own effect list."""

    def __init__(self, dev: Device, params: HardwareParams, on_change, title='',
                 description=None):
        super().__init__(title=title, description=description)
        self.p = params
        self.on_change = on_change
        self._loading = False
        self.effects = dev.hardware_effects()
        ids = [e.id for e in self.effects]
        if params.effect not in ids:
            params.effect = dev.closest_hardware_effect('spectrum_cycle') or (ids[0] if ids else '')
        self.effect_row = Adw.ComboRow(title=_('Built-in effect'),
                                       model=Gtk.StringList.new([e.label for e in self.effects]))
        if params.effect in ids:
            self.effect_row.set_selected(ids.index(params.effect))
        self.effect_row.connect('notify::selected', self._on_effect)
        self.add(self.effect_row)
        self.color = color_row(_('Color'), params.color, self._set('color'))
        self.add(self.color)
        self.speed = scale_row(_('Speed'), 1, 100, params.speed, self._set('speed'))
        self.add(self.speed)
        self.bright = scale_row(_('Brightness'), 0, 100, params.brightness, self._set('brightness'))
        self.add(self.bright)
        self._update_visibility()

    def _set(self, attr):
        def cb(v):
            if self._loading:
                return
            setattr(self.p, attr, v)
            self.on_change()
        return cb

    def load(self, effect: str, color: str, speed: int, brightness: int):
        """Show (and store) these values without treating them as a user edit."""
        self._loading = True
        try:
            self.p.effect, self.p.color, self.p.speed, self.p.brightness = (
                effect, color, speed, brightness)
            ids = [e.id for e in self.effects]
            if effect in ids:
                self.effect_row.set_selected(ids.index(effect))
            self.color.button.set_rgba(_rgba(color))
            self.speed.scale.set_value(speed)
            self.bright.scale.set_value(brightness)
        finally:
            self._loading = False
        self._update_visibility()

    def _update_visibility(self):
        e = next((x for x in self.effects if x.id == self.p.effect), None)
        self.color.set_visible(bool(e and e.has_color))
        self.speed.set_visible(bool(e and e.has_speed))
        self.bright.set_visible(bool(e and e.has_brightness))

    def _on_effect(self, row, _):
        if self._loading:
            return
        if self.effects:
            self.p.effect = self.effects[row.get_selected()].id
        self._update_visibility()
        self.on_change()


class SyncPage(Adw.PreferencesPage):
    def __init__(self, win: 'MainWindow'):
        super().__init__()
        self.win = win
        cfg, eng = win.cfg, win.engine

        g = Adw.PreferencesGroup()
        self.add(g)
        self.lights_row = Adw.SwitchRow(
            title=_('Lights'), subtitle=_('Off turns the LEDs of every device off. From a '
                                          'terminal: led-sync off / led-sync on'))
        self.lights_row.set_active(cfg.lights_enabled)
        self.lights_row.connect('notify::active',
                                lambda row, _pspec: win.app.set_lights(row.get_active()))
        g.add(self.lights_row)
        self.sync_row = Adw.SwitchRow(
            title=_('Sync'), subtitle=_('Checked devices share one effect, with colors streamed '
                                        'directly. When off, every device runs its own effect'))
        self.sync_row.set_active(cfg.sync_enabled)
        self.sync_row.connect('notify::active', self._on_sync)
        g.add(self.sync_row)

        self.add(SoftwareEffectEditor(cfg.sync, eng, win.save_later, title=_('Sync effect'),
                                      sync=True))

        self.g_dev = Adw.PreferencesGroup(
            title=_('Devices following Sync'),
            description=_("Unchecked devices run their own effect (set on the device's page)"))
        self.add(self.g_dev)
        self.dev_checks: dict[str, Gtk.CheckButton] = {}
        self._dev_rows = []

        adv = Adw.PreferencesGroup(title=_('Advanced'))
        self.add(adv)
        fps = Adw.SpinRow.new_with_range(5, 60, 5)
        fps.set_title(_('Frames per second'))
        fps.set_subtitle(_('Higher is smoother but sends more commands'))
        fps.set_value(cfg.fps)
        fps.connect('notify::value', self._on_fps)
        adv.add(fps)
        gpu = Adw.SpinRow.new_with_range(2, 30, 1)
        gpu.set_title(_('Graphics card updates (fps)'))
        gpu.set_subtitle(_('Each update costs ~9 ms of CPU in the amdgpu driver. Lower = lighter'))
        gpu.set_value(cfg.max_fps.get('gpu', 10))
        gpu.connect('notify::value', lambda r, _: eng.set_max_fps('gpu', int(r.get_value())))
        adv.add(gpu)
        self.rebuild()

    def _on_fps(self, row, _):
        self.win.cfg.fps = int(row.get_value())
        self.win.save_later()

    def rebuild(self):
        for r in self._dev_rows:
            self.g_dev.remove(r)
        self._dev_rows = []
        self.dev_checks.clear()
        eng = self.win.engine
        streamable = [d for d in eng.devices if d.streamable]
        if not streamable:
            r = Adw.ActionRow(title=_('No devices yet'), subtitle=eng.status)
            self.g_dev.add(r)
            self._dev_rows.append(r)
            return
        for d in streamable:
            r = Adw.ActionRow(title=d.name, subtitle=_(TYPE_LABELS.get(d.kind, d.kind)))
            chk = Gtk.CheckButton(active=eng.follows_sync(d), valign=Gtk.Align.CENTER)
            chk.connect('toggled', lambda b, k=d.key: self.win.set_follow(k, b.get_active()))
            r.add_prefix(chk)
            r.set_activatable_widget(chk)
            self.g_dev.add(r)
            self._dev_rows.append(r)
            self.dev_checks[d.key] = chk

    def _on_sync(self, row, _):
        self.win.engine.set_sync(row.get_active())
        self.win.app.tray_refresh()
        self.win.refresh_status()


class DevicePage(Adw.PreferencesPage):
    def __init__(self, win: 'MainWindow', dev: Device):
        super().__init__()
        self.win, self.dev = win, dev
        s = win.cfg.device(dev.key)

        head = Adw.PreferencesGroup(
            title=dev.name,
            description=f'{_(TYPE_LABELS.get(dev.kind, dev.kind))} · {dev.led_count} LED · {dev.location}')
        self.add(head)
        self.status_row = Adw.ActionRow(title=_('Running'), subtitle='')
        head.add(self.status_row)
        self.follow_row = None
        self._add_zone_sizes(win, dev)

        if dev.streamable:
            self.follow_row = Adw.SwitchRow(title=_('Follow Sync'))
            self.follow_row.set_active(win.engine.follows_sync(dev))
            self.follow_row.connect('notify::active',
                                    lambda r, _: win.set_follow(dev.key, r.get_active()))
            head.add(self.follow_row)

            own = Adw.PreferencesGroup(
                title=_('Own effect'),
                description=_("Used when this device isn't following Sync, or Sync is off"))
            self.add(own)
            self.kind_row = Adw.ComboRow(title=_('Type'), model=Gtk.StringList.new(
                [_('Built-in device effect (no CPU cost)'),
                 _('Software effect (rendered by LED Sync)')]))
            self.kind_row.set_selected(1 if s.mode == MODE_SOFTWARE else 0)
            self.kind_row.connect('notify::selected', self._on_kind)
            own.add(self.kind_row)
            self.hw_editor = HardwareEffectEditor(dev, s.hardware, win.save_later)
            self.sw_editor = SoftwareEffectEditor(s.software, win.engine, win.save_later, title='')
            self.add(self.hw_editor)
            self.add(self.sw_editor)
            self._update_kind()
            self.own_widgets = [own, self.hw_editor, self.sw_editor]
            self.own_hw, self.own_sw = self.hw_editor, self.sw_editor
        else:
            self.mimic_row = Adw.SwitchRow(
                title=_('Mimic Sync'),
                subtitle=_('While Sync is on, switch to the built-in effect closest to the Sync '
                           'effect. Matches type, color and speed, but not frame by frame'))
            self.mimic_row.set_active(s.mimic_sync)
            self.mimic_row.connect('notify::active', self._on_mimic)
            head.add(self.mimic_row)
            hw = HardwareEffectEditor(
                dev, s.hardware, win.save_later, title=_('Own effect'),
                description=_("This device can't take streamed colors. Every effect change is saved "
                              'to its flash memory (written once you stop adjusting for 1 second)'))
            self.add(hw)
            self.own_widgets = [hw]
            self.own_hw, self.own_sw = hw, None
        # Shown while the own effect is overridden by Sync, so its controls don't look live.
        self.overridden = Adw.ActionRow(
            title=_('Own effect is not in use'),
            subtitle='')
        self.overridden.add_prefix(Gtk.Image(icon_name='dialog-information-symbolic'))
        head.add(self.overridden)
        self.refresh()

    def _mirror_sync(self):
        """While Sync overrides this device, its own effect shows (and keeps) what Sync is
        actually applying, so turning Sync off for it continues the same look (and, for a
        flash-saving keyboard, needs no new write)."""
        cfg, eng, dev = self.win.cfg, self.win.engine, self.dev
        s = cfg.device(dev.key)
        changed = False
        if self.own_sw is not None:
            p = cfg.sync
            cur = s.software
            if (cur.effect, cur.colors, cur.speed, cur.brightness, cur.wave_size) != (
                    p.effect, p.colors, p.speed, p.brightness, p.wave_size):
                self.own_sw.load(p)
                changed = True
        hw = eng._closest_hw(dev, cfg.sync)
        if hw and self.own_hw is not None:
            h = s.hardware
            if (h.effect, h.color, h.speed, h.brightness) != hw:
                self.own_hw.load(*hw)
                changed = True
        if changed:
            self.win.save_later()

    def _add_zone_sizes(self, win, dev):
        if not isinstance(dev, OpenRGBDevice):
            return
        zones = [(i, z) for i, z in enumerate(dev.ctrl.zones) if z.leds_min != z.leds_max]
        if not zones:
            return
        group = Adw.PreferencesGroup(
            title=_('LED count'),
            description=_('Headers can’t report how many LEDs are attached, so LED Sync starts '
                          'empty ones at {n}. Raise it if a long chain is only partly lit; '
                          'extra LEDs are ignored. Set 0 for a header with nothing on it.'
                          ).format(n=DEFAULT_ZONE_LEDS))
        self.add(group)
        self._zone_src = {}
        for _i, z in zones:
            row = Adw.SpinRow.new_with_range(z.leds_min, min(z.leds_max, 300), 1)
            row.set_title(z.name)
            row.set_value(z.leds_count)
            row.connect('notify::value', lambda r, _p, name=z.name: self._zone_changed(name, r))
            group.add(row)

    def _zone_changed(self, name, row):
        # Resizing makes OpenRGB re-enumerate (and this page is rebuilt), so wait until
        # the value stops changing.
        if self._zone_src.get(name):
            GLib.source_remove(self._zone_src[name])

        def apply():
            self._zone_src[name] = 0
            self.win.engine.set_zone_size(self.dev.key, name, int(row.get_value()))
            return GLib.SOURCE_REMOVE
        self._zone_src[name] = GLib.timeout_add(1200, apply)

    def _on_kind(self, row, _):
        self.win.cfg.device(self.dev.key).mode = MODE_SOFTWARE if row.get_selected() else MODE_HARDWARE
        self._update_kind()
        self.win.save_later()

    def _update_kind(self):
        sw = self.win.cfg.device(self.dev.key).mode == MODE_SOFTWARE
        self.hw_editor.set_visible(not sw)
        self.sw_editor.set_visible(sw)

    def _on_mimic(self, row, _):
        self.win.cfg.device(self.dev.key).mimic_sync = row.get_active()
        self.win.save_later()

    def refresh(self):
        self.status_row.set_subtitle(self.win.engine.describe(self.dev) or '—')
        cfg, eng, dev = self.win.cfg, self.win.engine, self.dev
        if not hasattr(self, 'overridden'):
            return
        if not cfg.sync_enabled:
            synced = False
        elif dev.streamable:
            synced = eng.follows_sync(dev)
        else:
            synced = cfg.device(dev.key).mimic_sync
        for w in self.own_widgets:
            w.set_sensitive(not synced)
        if synced:
            self._mirror_sync()
        self.overridden.set_visible(synced)
        self.overridden.set_subtitle(
            _('This device follows Sync, so change speed, color and brightness on the Sync '
              'page. Turn off “Follow Sync” to use the effect below.') if dev.streamable else
            _('This device mimics Sync, so change speed, color and brightness on the Sync '
              'page. Turn off “Mimic Sync” to use the effect below.'))


class MainWindow(Adw.ApplicationWindow):
    def __init__(self, app: 'LedSyncApp'):
        super().__init__(application=app, title='LED Sync', default_width=920, default_height=780)
        self.set_hide_on_close(True)
        self.app = app
        self.cfg: Config = app.cfg
        self.engine: Engine = app.engine
        self._save_src = 0
        self.pages: dict[str, Gtk.Widget] = {}
        self.side_rows: dict[str, Gtk.ListBoxRow] = {}

        # --- sidebar
        self.listbox = Gtk.ListBox(selection_mode=Gtk.SelectionMode.SINGLE)
        self.listbox.add_css_class('navigation-sidebar')
        self.listbox.set_header_func(self._header)
        self.listbox.connect('row-selected', self._on_select)
        side_tb = Adw.ToolbarView()
        side_tb.add_top_bar(Adw.HeaderBar())
        side_tb.set_content(Gtk.ScrolledWindow(child=self.listbox, vexpand=True))
        sidebar = Adw.NavigationPage(title='LED Sync', child=side_tb)

        # --- content
        self.stack = Gtk.Stack(transition_type=Gtk.StackTransitionType.CROSSFADE)
        content_tb = Adw.ToolbarView()
        header = Adw.HeaderBar()
        self.title = Adw.WindowTitle(title=_('Sync'), subtitle=self.engine.status)
        header.set_title_widget(self.title)
        restart = Gtk.Button(icon_name='view-refresh-symbolic',
                             tooltip_text=_('Restart all effects from the beginning, together'))
        restart.connect('clicked', lambda *_: self.engine.restart_phase())
        menu = Gio.Menu()
        languages = Gio.Menu()
        for code, name in i18n.LANGUAGES.items():
            # Radio items: the stateful app.language action marks the current one.
            languages.append(_(name) if code == 'auto' else name, f'app.language::{code}')
        menu.append_submenu(_('Language'), languages)
        menu.append(_('Check for Updates…'), 'app.check-updates')
        menu.append(_('About LED Sync'), 'app.about')
        header.pack_end(Gtk.MenuButton(icon_name='open-menu-symbolic', menu_model=menu,
                                       tooltip_text=_('Menu')))
        header.pack_end(restart)
        content_tb.add_top_bar(header)
        self.banner = Adw.Banner(button_label=_('Set Up…'), revealed=False)
        self.banner.connect('button-clicked', lambda *_: app.setup_openrgb())
        content_tb.add_top_bar(self.banner)
        content_tb.set_content(self.stack)
        self.content = Adw.NavigationPage(title=_('Sync'), child=content_tb)

        split = Adw.NavigationSplitView(sidebar=sidebar, content=self.content)
        split.set_min_sidebar_width(260)
        self.toasts = Adw.ToastOverlay(child=split)
        self.set_content(self.toasts)

        self.sync_page = SyncPage(self)
        self.pages['sync'] = self.sync_page
        self.stack.add_named(self.sync_page, 'sync')
        self.rebuild()
        GLib.timeout_add_seconds(1, self._tick)

    # ------------------------------------------------------------ sidebar
    def _header(self, row, before):
        sec = getattr(row, 'section', None)
        prev = getattr(before, 'section', None) if before else None
        if sec and sec != prev:
            lbl = Gtk.Label(label=sec, xalign=0, margin_start=12, margin_top=12, margin_bottom=4)
            lbl.add_css_class('heading')
            lbl.add_css_class('dim-label')
            row.set_header(lbl)
        else:
            row.set_header(None)

    def _add_side(self, key, title, section):
        row = Adw.ActionRow(title=title)
        row.key, row.section = key, section
        self.listbox.append(row)
        self.side_rows[key] = row

    def rebuild(self):
        selected = self.listbox.get_selected_row()
        sel_key = getattr(selected, 'key', 'sync')
        self.listbox.remove_all()
        self.side_rows.clear()
        for key in [k for k in self.pages if k != 'sync']:
            self.stack.remove(self.pages.pop(key))
        self.sync_page.rebuild()
        self._add_side('sync', _('Sync'), None)
        groups = [(_('Devices'), True), (_('Built-in effects only'), False)]
        for section, streamable in groups:
            for d in self.engine.devices:
                if d.streamable == streamable:
                    self._add_side(d.key, d.name, section)
                    page = DevicePage(self, d)
                    self.pages[d.key] = page
                    self.stack.add_named(page, d.key)
        self.listbox.select_row(self.side_rows.get(sel_key) or self.side_rows['sync'])
        self.refresh_status()

    def _on_select(self, lb, row):
        if row is None:
            return
        self.stack.set_visible_child_name(row.key)
        title = _('Sync') if row.key == 'sync' else row.get_title()
        self.title.set_title(title)
        self.content.set_title(title)

    # ------------------------------------------------------------- status
    def refresh_banner(self):
        eng = self.engine
        if eng.openrgb_connected or self.app.setup_running:
            self.banner.set_revealed(False)
            return
        if eng.openrgb is None:
            self.banner.set_title(_('OpenRGB is not installed. LED Sync needs it for the '
                                    'motherboard, RAM and most other devices.'))
        elif openrgb_runtime.missing_requirements():
            self.banner.set_title(_('OpenRGB cannot reach your devices yet: device access '
                                    'rules or the i2c-dev module are missing.'))
        else:
            self.banner.set_revealed(False)
            return
        self.banner.set_revealed(True)

    def refresh_status(self):
        eng = self.engine
        self.title.set_subtitle(eng.status)
        self.refresh_banner()
        n = sum(1 for d in eng.devices if (p := eng.plans.get(d.key))
                and (p.kind == STREAM_SYNC or p.via_sync))
        self.side_rows['sync'].set_subtitle(
            _('Lights off') if not self.cfg.lights_enabled else
            _('On · {n} devices').format(n=n) if self.cfg.sync_enabled else _('Off'))
        for d in eng.devices:
            row = self.side_rows.get(d.key)
            if row:
                row.set_subtitle(eng.describe(d).split(' · ')[0])
            page = self.pages.get(d.key)
            if isinstance(page, DevicePage):
                page.refresh()

    def _tick(self):
        if self.get_mapped():
            self.refresh_status()
        return GLib.SOURCE_CONTINUE

    def notify(self, text, timeout=4) -> Adw.Toast:
        toast = Adw.Toast(title=text, timeout=timeout)
        self.toasts.add_toast(toast)
        return toast

    # ------------------------------------------------------------ actions
    def set_follow(self, key: str, value: bool):
        """Single entry point for the Sync-page checkbox and the device-page switch."""
        if self.engine.follows_sync(next(d for d in self.engine.devices if d.key == key)) != value:
            self.engine.set_follow_sync(key, value)
        chk = self.sync_page.dev_checks.get(key)
        if chk and chk.get_active() != value:
            chk.set_active(value)
        page = self.pages.get(key)
        if isinstance(page, DevicePage) and page.follow_row and page.follow_row.get_active() != value:
            page.follow_row.set_active(value)
        self.refresh_status()

    def save_later(self):
        if self._save_src:
            GLib.source_remove(self._save_src)
        self._save_src = GLib.timeout_add(600, self._save_now)

    def _save_now(self):
        self._save_src = 0
        self.cfg.save()
        return GLib.SOURCE_REMOVE


class LedSyncApp(Adw.Application):
    def __init__(self, hidden: bool):
        super().__init__(application_id=APP_ID, register_session=True)
        self.start_hidden = hidden
        self.cfg = Config.load()
        i18n.set_language(self.cfg.language)
        self.engine = Engine(self.cfg)
        self.window: MainWindow | None = None
        self.tray: TrayIcon | None = None
        self._first = True
        self.restart_requested = False
        self._checking_toast = None
        self.setup_running = False

    def do_startup(self):
        Adw.Application.do_startup(self)
        self.hold()   # keep running in the tray when the window is closed
        # "When the PC is off, the LEDs are off": shutdown/sleep via logind, the GNOME
        # session ending (logout, or power off from the menu), and plain SIGTERM.
        self.power = PowerWatcher(self.engine.lights_off, self.engine.lights_on)
        self.power.start()
        self.connect('query-end', self._on_session_end)
        GLib.unix_signal_add(GLib.PRIORITY_DEFAULT, signal.SIGTERM, self._on_sigterm)
        about = Gio.SimpleAction.new('about', None)
        about.connect('activate', self._on_about)
        self.add_action(about)
        lang = Gio.SimpleAction.new_stateful('language', GLib.VariantType.new('s'),
                                             GLib.Variant('s', self.cfg.language))
        lang.connect('change-state', lambda a, v: self.set_language(v.get_string()))
        self.add_action(lang)
        # Stateful so `led-sync on|off|status` can drive it over D-Bus (org.gtk.Actions).
        lights = Gio.SimpleAction.new_stateful('lights', None,
                                               GLib.Variant('b', self.cfg.lights_enabled))
        lights.connect('change-state', lambda a, v: self.set_lights(v.get_boolean()))
        self.add_action(lights)
        self.update_action = Gio.SimpleAction.new('check-updates', None)
        self.update_action.connect('activate', self._on_check_updates)
        self.add_action(self.update_action)
        self.engine.listeners.append(lambda: GLib.idle_add(self._devices_changed))
        self.engine.start()
        self.tray = TrayIcon(APP_ID, 'LED Sync', 'preferences-color-symbolic', self.show_window, [
            (lambda: _('Open LED Sync'), self.show_window),
            (lambda: _('Turn lights off') if self.cfg.lights_enabled else _('Turn lights on'),
             lambda: self.set_lights(not self.cfg.lights_enabled)),
            (lambda: _('Turn Sync off') if self.cfg.sync_enabled else _('Turn Sync on'),
             self.toggle_sync),
            (lambda: _('Restart effects'), self.engine.restart_phase),
            None,
            (lambda: _('Check for Updates…'), lambda: self.update_action.activate(None)),
            (lambda: _('Quit'), self.quit_app),
        ])
        try:
            self.tray.start()
        except Exception:  # noqa: BLE001 - app still works without a tray
            log.exception('tray icon unavailable')

    def do_activate(self):
        if self._first and self.start_hidden:
            self._first = False
            return
        self._first = False
        self.show_window()

    def show_window(self):
        if self.window is None:
            self.window = MainWindow(self)
        self.window.present()

    def set_language(self, code: str):
        """Switch the UI language now: rebuild the window and refresh the tray menu."""
        if code not in i18n.LANGUAGES or code == self.cfg.language:
            return
        self.cfg.language = code
        self.cfg.save()
        i18n.set_language(code)
        self.lookup_action('language').set_state(GLib.Variant('s', code))
        self.tray_refresh()
        if self.window is not None:
            # Rebuild the window in the new language, keeping the selected page.
            old, self.window = self.window, None
            sel = getattr(old.listbox.get_selected_row(), 'key', 'sync')
            self.show_window()
            row = self.window.side_rows.get(sel)
            if row:
                self.window.listbox.select_row(row)
            old.set_hide_on_close(False)
            old.destroy()

    def set_lights(self, enabled: bool):
        if enabled != self.cfg.lights_enabled:
            log.info('lights %s', 'on' if enabled else 'off')
            self.engine.set_lights(enabled)
        self.lookup_action('lights').set_state(GLib.Variant('b', enabled))
        if self.window:
            self.window.sync_page.lights_row.set_active(enabled)
            self.window.refresh_status()
        self.tray_refresh()

    def toggle_sync(self):
        enabled = not self.cfg.sync_enabled
        self.engine.set_sync(enabled)
        if self.window:
            self.window.sync_page.sync_row.set_active(enabled)
        self.tray_refresh()

    def tray_refresh(self):
        if self.tray:
            self.tray.refresh()

    def _devices_changed(self):
        if self.window:
            self.window.rebuild()
        return GLib.SOURCE_REMOVE

    def quit_app(self, lights_off: bool = False):
        # Quit from the menu: streamed devices are left on a matching built-in effect.
        # Session end / SIGTERM: the PC is going away, so blank the standby-lit ones.
        self.engine.stop(lights_off=lights_off)
        self.power.stop()
        if self.tray:
            self.tray.stop()
        self.release()
        self.quit()

    def _on_session_end(self, *_args):
        log.info('session ending: turning the lights off')
        self.engine.lights_off()
        # If the logout/shutdown gets cancelled we are still running: come back.
        GLib.timeout_add_seconds(60, lambda: (self.engine.lights_on(), False)[1])

    def _on_sigterm(self):
        log.info('SIGTERM: turning the lights off and quitting')
        self.quit_app(lights_off=True)
        return GLib.SOURCE_REMOVE

    # ---- updates (GitHub Releases); network only when the user asks
    def _in_background(self, work, done, errors=(upd.UpdateError,)):
        """Run work() in a thread, then done(result, error) on the main loop."""
        def run():
            try:
                result, error = work(), None
            except errors as e:
                result, error = None, str(e)
            except Exception as e:  # noqa: BLE001 - surface anything unexpected to the user
                result, error = None, _('Unexpected error: {error}').format(error=e)
            GLib.idle_add(lambda: (done(result, error), False)[1])
        threading.Thread(target=run, daemon=True).start()

    def _alert(self, heading, body, responses, default=None, on_response=None):
        dlg = Adw.AlertDialog(heading=heading, body=body)
        for rid, label, appearance in responses:
            dlg.add_response(rid, label)
            if appearance:
                dlg.set_response_appearance(rid, appearance)
        if default:
            dlg.set_default_response(default)
        if on_response:
            dlg.connect('response', lambda _d, rid: on_response(rid))
        dlg.present(self.window)

    def _on_check_updates(self, *_args):
        self.show_window()        # results are shown in the window (also from the tray)
        self.update_action.set_enabled(False)
        self._checking_toast = self.window.notify(_('Checking for updates…'), timeout=0)
        self._in_background(upd.fetch_latest, self._on_release_info)

    def _on_release_info(self, release, error):
        self.update_action.set_enabled(True)
        if self._checking_toast:
            self._checking_toast.dismiss()
            self._checking_toast = None
        if error:
            self._alert(_('Could not check for updates'), error, [('ok', _('OK'), None)])
        elif release is None:
            self.window.notify(_('No release has been published yet.'))
        elif not upd.is_newer(release.version):
            self.window.notify(_('LED Sync {version} is up to date.').format(version=VERSION))
        else:
            notes = upd.plain_notes(release.notes)
            body = _('Version {new} is available. You have {current}.').format(new=release.version, current=VERSION)
            if notes:
                body += '\n\n' + notes
            responses = [('later', _('Later'), None), ('page', _('Open Release Page'), None)]
            if upd.installed_from_deb() and release.deb_url:
                responses.append(('install', _('Install'), Adw.ResponseAppearance.SUGGESTED))
            else:
                body += '\n\n' + _('This copy was not installed from the .deb package. Update it '
                                   'with git pull and ./install.sh, or install the .deb from the '
                                   'release page.')
            self._alert(_('Update Available'), body, responses,
                        default='install' if responses[-1][0] == 'install' else 'page',
                        on_response=lambda rid: self._on_update_choice(rid, release))

    def _on_update_choice(self, rid, release):
        if rid == 'page':
            Gtk.UriLauncher.new(release.page_url).launch(self.window, None, None, None)
        elif rid == 'install':
            self.update_action.set_enabled(False)
            self.window.notify(_('Downloading {file}…').format(file=release.deb_name))
            self._in_background(lambda: upd.download_deb(release),
                                lambda path, err: self._on_downloaded(path, err, release))

    def _on_downloaded(self, path, error, release):
        if error:
            self.update_action.set_enabled(True)
            self._alert(_('Update failed'), error, [('ok', _('OK'), None)])
            return
        try:
            proc = Gio.Subprocess.new(upd.install_command(path),
                                      Gio.SubprocessFlags.STDOUT_PIPE | Gio.SubprocessFlags.STDERR_MERGE)
        except GLib.Error as e:
            self.update_action.set_enabled(True)
            self._alert(_('Update failed'),
                        _('Could not start the installer: {error}').format(error=e.message),
                        [('ok', _('OK'), None)])
            return
        proc.communicate_utf8_async(None, None, self._on_installed, release)

    def _on_installed(self, proc, result, release):
        self.update_action.set_enabled(True)
        try:
            _ok, out, _err = proc.communicate_utf8_finish(result)
        except GLib.Error as e:
            out = e.message
        status = proc.get_exit_status() if proc.get_if_exited() else -1
        if status == 0:
            self._alert(_('Update Installed'),
                        _('LED Sync {version} is installed. Restart LED Sync to use the new '
                          'version; the lights pause for a few seconds while it restarts.'
                          ).format(version=release.version),
                        [('later', _('Later'), None),
                         ('restart', _('Restart Now'), Adw.ResponseAppearance.SUGGESTED)],
                        default='restart', on_response=self._on_restart_choice)
        elif status in (126, 127):  # pkexec: authorization dismissed / not authorized
            self.window.notify(_('Update cancelled.'))
        else:
            tail = '\n'.join((out or '').strip().splitlines()[-6:])
            self._alert(_('Update failed'),
                        _('The installer exited with code {code}.').format(code=status)
                        + '\n\n' + tail, [('ok', _('OK'), None)])

    def _on_restart_choice(self, rid):
        if rid == 'restart':
            self.restart_requested = True
            self.quit_app()

    # ---- OpenRGB setup assistant
    def setup_openrgb(self):
        eng = self.engine
        found = eng.locate_openrgb()
        missing = openrgb_runtime.missing_requirements()
        if found is None:
            body = _('LED Sync will download OpenRGB {version} ({size} MB) from codeberg.org, '
                     'check it against a known checksum and keep it in your home folder. '
                     'Then it installs OpenRGB’s device access rules and loads the i2c-dev '
                     'module; you will be asked for your password once.').format(
                version=openrgb_runtime.OPENRGB_VERSION,
                size=round(openrgb_runtime.APPIMAGE_SIZE / 1e6))
            body += '\n\n' + _('Prefer your distribution’s package? Install it (for example '
                                'sudo apt install openrgb) and restart LED Sync. Older OpenRGB '
                                'versions may not support all devices.')
        else:
            body = _('OpenRGB was found ({where}). LED Sync will install its device access '
                     'rules and load the i2c-dev module; you will be asked for your '
                     'password.').format(where=found[2])
            if not missing:
                body = _('OpenRGB is installed and set up. Starting it…')
        self._alert(_('Set Up OpenRGB'), body,
                    [('cancel', _('Cancel'), None),
                     ('setup', _('Set Up'), Adw.ResponseAppearance.SUGGESTED)],
                    default='setup',
                    on_response=lambda rid: rid == 'setup' and self._run_setup(found is None))

    def _run_setup(self, download: bool):
        self.setup_running = True
        if self.window:
            self.window.refresh_banner()
        toast = self.window.notify(_('Setting up OpenRGB…'), timeout=0)
        progress = {'last': -1}

        def report(frac):
            pct = int(frac * 100) // 10 * 10
            if pct != progress['last']:
                progress['last'] = pct
                GLib.idle_add(lambda: (toast.set_title(
                    _('Downloading OpenRGB… {pct}%').format(pct=pct)), False)[1])

        def work():
            if download:
                appimage = openrgb_runtime.download_appimage(report)
                GLib.idle_add(lambda: (toast.set_title(_('Unpacking OpenRGB…')), False)[1])
                openrgb_runtime.extract_appimage(appimage)
            cmd, env, _desc = self.engine.locate_openrgb()
            if openrgb_runtime.missing_requirements():
                rules = openrgb_runtime.generate_udev_rules(cmd, env)
                return openrgb_runtime.root_setup_command(rules)
            return None

        def done(root_cmd, error):
            if error:
                self._setup_finished(toast, error)
            elif root_cmd is None:
                self._setup_finished(toast, None)
            else:
                toast.set_title(_('Waiting for your password…'))
                try:
                    proc = Gio.Subprocess.new(root_cmd, Gio.SubprocessFlags.STDOUT_PIPE
                                              | Gio.SubprocessFlags.STDERR_MERGE)
                except GLib.Error as e:
                    self._setup_finished(toast, e.message)
                    return
                proc.communicate_utf8_async(
                    None, None, lambda p, res: self._root_setup_done(p, res, toast))

        self._in_background(work, done, errors=(openrgb_runtime.SetupError, OSError))

    def _root_setup_done(self, proc, res, toast):
        try:
            _ok, out, _err = proc.communicate_utf8_finish(res)
        except GLib.Error as e:
            out = e.message
        status = proc.get_exit_status() if proc.get_if_exited() else -1
        if status in (126, 127):
            self._setup_finished(toast, _('Setup cancelled.'), cancelled=True)
        elif status != 0:
            tail = '\n'.join((out or '').strip().splitlines()[-4:])
            self._setup_finished(toast, _('The setup step exited with code {code}.').format(
                code=status) + '\n\n' + tail)
        else:
            self._setup_finished(toast, None)

    def _setup_finished(self, toast, error, cancelled=False):
        self.setup_running = False
        toast.dismiss()
        if error and cancelled:
            self.window.notify(error)
        elif error:
            self._alert(_('OpenRGB setup failed'), error, [('ok', _('OK'), None)])
        else:
            self.window.notify(_('OpenRGB is set up. Detecting devices…'))
            self.engine.locate_openrgb()
            self.engine.restart_openrgb()
        if self.window:
            self.window.refresh_banner()

    def _on_about(self, *_args):
        dlg = Adw.AboutDialog(
            application_name='LED Sync',
            application_icon='preferences-color',
            version=VERSION,
            website=upd.HOMEPAGE,
            issue_url=upd.HOMEPAGE + '/issues',
            developer_name='Huy Pham',
            copyright='© 2026 Huy Pham',
            license_type=Gtk.License.GPL_3_0,
            comments=_('Synchronized RGB lighting across all devices on Linux, on top of the '
                       'OpenRGB SDK server.') + '\n\n' + _(
                'Unofficial project, not affiliated with any hardware vendor or the OpenRGB '
                'project. Device protocols are undocumented; use at your own risk. NO WARRANTY.'),
        )
        dlg.add_credit_section(_('Device protocols'), [
            'OpenRGB https://gitlab.com/CalcProgrammer1/OpenRGB',
            'sonix-keyboard-studio https://github.com/donglover69/sonix-keyboard-studio',
        ])
        dlg.add_legal_section(
            _('Trademarks'), None, Gtk.License.CUSTOM,
            _('“Gigabyte”, “AORUS”, “RGB Fusion”, “Keychron”, “Logitech”, “LIGHTSYNC” and other '
              'product names are trademarks of their respective owners, used only to identify '
              'compatible hardware.'))
        dlg.present(self.window)


def run(hidden: bool = False) -> int:
    app = LedSyncApp(hidden)
    status = app.run([])
    if app.restart_requested:
        # Replace this process with the newly installed version (same interpreter, same
        # PYTHONPATH as set by the launcher), and show the window again.
        os.execv(sys.executable, [sys.executable, '-m', 'ledsync'])
    return status
