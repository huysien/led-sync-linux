# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 Huy Pham
"""Device backends with a common interface used by the engine.

Every device can run its *own built-in* (hardware) effects. Devices that are `streamable`
can additionally show colors computed by LED Sync, frame by frame (Sync or software
effects). Devices that can't be streamed safely (e.g. the Keychron K6, whose every update
is written to flash) only ever get built-in effects.
"""
from __future__ import annotations

import logging
import os
import time
from dataclasses import dataclass

from . import gpu_i2c, keychron, logitech
from .effects import hex_to_rgb
from .sdk import (COLOR_MODE_PER_LED, COLOR_MODE_SPECIFIC, MODE_FLAG_AUTOMATIC_SAVE,
                  Controller, OpenRGBClient)

log = logging.getLogger(__name__)
RGB = tuple[int, int, int]

# Display order (also used for spatial effects: the wave flows in this order).
TYPE_ORDER = ['gpu', 'dram', 'motherboard', 'cooler', 'ledstrip', 'case', 'keyboard', 'mouse']

TYPE_LABELS = {
    'gpu': 'Graphics card', 'dram': 'RAM', 'motherboard': 'Motherboard', 'keyboard': 'Keyboard',
    'mouse': 'Mouse', 'cooler': 'Cooler', 'ledstrip': 'LED strip', 'case': 'Case',
}

SUPPORTED_GPUS = {
    '1002:7550 1458:2424': 'Gigabyte Radeon RX 9070 XT GAMING OC',
}

# Closest built-in effect for each LED Sync effect, by (lowercase) name, in preference order.
CLOSEST = {
    'static': ['static'],
    'breathing': ['breathing'],
    # No blink built in (e.g. Keychron K6): a steady color in the Sync color beats a
    # breathing pulse that runs out of step with the flashing devices.
    'flashing': ['flashing', 'flash', 'static'],
    'spectrum_cycle': ['spectrum cycle', 'color cycle', 'cycle', 'rainbow'],
    'color_shift': ['color shift', 'spectrum cycle', 'color cycle', 'cycle'],
    'rainbow_wave': ['rainbow wave', 'horizontal gradient / rainbow wave', 'color wave',
                     'wave', 'rainbow', 'spectrum cycle', 'color cycle'],
    'off': ['off'],
}


@dataclass(frozen=True)
class HwEffect:
    id: str
    label: str
    has_color: bool
    has_speed: bool
    has_brightness: bool


def _frac(speed: int) -> float:
    """UI speed 1..100 (slow..fast) -> 0..1."""
    return (min(max(speed, 1), 100) - 1) / 99


class Device:
    key: str
    name: str
    kind: str
    led_count: int
    location: str = ''
    streamable: bool = True
    # For 'native' Sync effects (rainbow wave), use the device's built-in version. Mice
    # stream instead: they have a handful of LEDs (a wave there is just a color cycle),
    # and OpenRGB's legacy Logitech driver claims software control at startup, after
    # which the mouse's built-in effects no longer animate (seen on the G102).
    native_sync_effects: bool = True

    # --- built-in effects ---------------------------------------------------
    def hardware_effects(self) -> list[HwEffect]:
        return []

    def apply_hardware_effect(self, effect_id: str, color: str, speed: int, brightness: int):
        """speed 1..100 (slow..fast), brightness 0..100, color '#rrggbb'."""
        raise NotImplementedError

    def closest_hardware_effect(self, sync_effect: str) -> str | None:
        effects = self.hardware_effects()
        by_name = {e.label.lower(): e.id for e in effects}
        by_name.update({e.id.lower(): e.id for e in effects})
        for name in CLOSEST.get(sync_effect, []):   # in order of preference
            if name in by_name:
                return by_name[name]
            # Numbered variants, e.g. the IT5711's "Wave 1" .. "Wave 4".
            numbered = sorted(eid for label, eid in by_name.items()
                              if label.startswith(name + ' '))
            if numbered:
                return numbered[0]
        return effects[0].id if effects else None

    # --- streaming ----------------------------------------------------------
    def led_zone_index(self) -> list[int]:
        """Each LED's position within its own zone (strip, fan header, RAM stick)."""
        return list(range(max(1, self.led_count)))

    def prepare(self):
        """Put the device into a state where write() shows colors directly."""

    def write(self, colors: list[RGB]):
        raise NotImplementedError

    def release(self):
        """Streaming stopped (the engine applies the device's next effect itself)."""


class OpenRGBDevice(Device):
    DIRECT_NAMES = ('direct', 'custom')

    def __init__(self, client: OpenRGBClient, ctrl: Controller):
        self.client = client
        self.ctrl = ctrl
        self.key = ctrl.key
        self.name = ctrl.name
        self.kind = ctrl.type_name
        self.led_count = ctrl.led_count
        self.location = ctrl.location
        self.direct_idx = next((i for i, m in enumerate(ctrl.modes)
                                if m.name.lower() in self.DIRECT_NAMES), None)
        # Streaming into a mode that auto-saves would rewrite flash on every frame.
        self.streamable = (self.direct_idx is not None and
                           not ctrl.modes[self.direct_idx].flags & MODE_FLAG_AUTOMATIC_SAVE)
        self.native_sync_effects = self.kind != 'mouse'
        # Another OpenRGB driver for the same physical device whose built-in effects work
        # when this one's don't (set by the engine's dedupe; see hw_twin docs below).
        self.hw_twin: 'OpenRGBDevice | None' = None

    # A G102 is exposed by OpenRGB twice. LED Sync streams through the legacy driver (it
    # keeps the mouse in onboard mode, so the DPI button works) but that driver claims
    # software control, which stops the mouse's built-in effects from animating. The
    # HID++ driver's built-in effects do work and don't leave onboard mode, so built-in
    # effects go through the twin.
    def set_hw_twin(self, twin: 'OpenRGBDevice'):
        self.hw_twin = twin
        self.native_sync_effects = True

    @property
    def index(self) -> int:
        return self.ctrl.index

    def led_zone_index(self) -> list[int]:
        out = []
        for z in self.ctrl.zones:
            out.extend(range(z.leds_count))
        return out if len(out) == self.led_count else list(range(max(1, self.led_count)))

    def hardware_effects(self) -> list[HwEffect]:
        if self.hw_twin is not None:
            return self.hw_twin.hardware_effects()
        out = []
        for i, m in enumerate(self.ctrl.modes):
            if i == self.direct_idx:
                continue
            out.append(HwEffect(m.name, m.name,
                                m.color_mode in (COLOR_MODE_SPECIFIC, COLOR_MODE_PER_LED),
                                m.speed_min != m.speed_max,
                                m.brightness_min != m.brightness_max))
        return out

    def apply_hardware_effect(self, effect_id, color, speed, brightness):
        if self.hw_twin is not None:
            self.hw_twin.apply_hardware_effect(effect_id, color, speed, brightness)
            # The twin (HID++) stores the effect in the mouse, which shows it again in
            # onboard mode. 'Off' also has to go through this driver: tested on a G102, Off
            # via HID++ alone leaves it lit, and via the legacy driver alone too when the
            # stored effect is a lit one. Both together, then onboard mode, turn it off.
            if effect_id.lower() == 'off' and self._own_mode(effect_id) is not None:
                time.sleep(0.5)   # OpenRGB handles the twin's write asynchronously
                self._apply_own(effect_id, color, speed, brightness)
            time.sleep(0.5)       # switching to onboard mode before that write lands
            #                       leaves the mouse in host mode (DPI button dead)
            if logitech.ensure_onboard_mode(self.hw_twin.location):
                log.info('%s: back to onboard mode after a built-in effect', self.name)
            return
        self._apply_own(effect_id, color, speed, brightness)

    def _own_mode(self, name: str) -> int | None:
        return next((i for i, m in enumerate(self.ctrl.modes)
                     if m.name == name and i != self.direct_idx), None)

    def _apply_own(self, effect_id, color, speed, brightness):
        idx = next((i for i, m in enumerate(self.ctrl.modes) if m.name == effect_id), None)
        if idx is None:
            raise ValueError(f'{self.name}: no mode {effect_id!r}')
        m = self.ctrl.modes[idx]
        if m.speed_min != m.speed_max:
            # OpenRGB convention: speed_min is the slow end (works if it counts down too).
            m.speed = round(m.speed_min + (m.speed_max - m.speed_min) * _frac(speed))
        if m.brightness_min != m.brightness_max:
            m.brightness = round(m.brightness_min +
                                 (m.brightness_max - m.brightness_min) * brightness / 100)
        r, g, b = hex_to_rgb(color)
        if m.color_mode == COLOR_MODE_SPECIFIC and m.colors_max > 0:
            n = max(m.colors_min, 1)
            m.colors = [r | (g << 8) | (b << 16)] * n
        self.client.update_mode(self.index, idx, m)
        if m.color_mode == COLOR_MODE_PER_LED and self.led_count:
            self.client.update_leds(self.index, [(r, g, b)] * self.led_count)

    def prepare(self):
        self.client.update_mode(self.index, self.direct_idx, self.ctrl.modes[self.direct_idx])

    def write(self, colors: list[RGB]):
        self.client.update_leds(self.index, colors)


class FusionGPUDevice(Device):
    """RX 9070 XT GAMING OC over raw I2C (OpenRGB 1.1 can't drive it).
    Streaming uses the direct register on one zone; built-in effects use the mode register
    on all four zones."""

    MODES = [  # id, mode value, has_color
        ('Color Cycle', gpu_i2c.MODE_COLOR_CYCLE, False),
        ('Static', gpu_i2c.MODE_STATIC, True),
        ('Breathing', 0x02, True),
        ('Flashing', 0x03, True),
        ('Double Flash', 0x04, True),
        ('Wave', 0x06, False),
        ('Gradient', 0x07, True),
        ('Color Shift', 0x08, True),
        ('Dazzle', 0x0A, False),
        ('Off', 0x00, False),
    ]

    def __init__(self, bus: str, name: str, subsystem: str, zones: list[int]):
        self.bus = bus
        self.key = f'gpu:fusion2:{subsystem}'
        self.name = name
        self.kind = 'gpu'
        self.led_count = 1
        self.location = f'I2C {bus} @0x75'
        self.zones = tuple(zones)
        self.hw: gpu_i2c.FusionGPU | None = None

    def hardware_effects(self):
        return [HwEffect(i, i, c, v not in (0x01, 0x00), v != 0x00) for i, v, c in self.MODES]

    def apply_hardware_effect(self, effect_id, color, speed, brightness):
        value = next(v for i, v, _ in self.MODES if i == effect_id)
        hw = self.hw or gpu_i2c.FusionGPU(self.bus)
        try:
            hw.set_mode(value, hex_to_rgb(color),
                        speed=1 + round(5 * _frac(speed)),              # 1 slowest .. 6
                        brightness=max(1, round(10 * brightness / 100)))
        finally:
            if hw is not self.hw:
                hw.close()

    def prepare(self):
        if self.hw is None:
            self.hw = gpu_i2c.FusionGPU(self.bus)

    def write(self, colors: list[RGB]):
        self.hw.set_direct(colors[0], self.zones)

    def release(self):
        if self.hw is not None:
            self.hw.close()
            self.hw = None

    @staticmethod
    def detect(zones: list[int]) -> 'FusionGPUDevice | None':
        sub = gpu_i2c.pci_subsystem()
        if sub not in SUPPORTED_GPUS:
            return None
        bus = gpu_i2c.find_bus()
        # The bus shows up in sysfs even without the i2c-dev module, but /dev/i2c-N
        # (needed to talk to it) only exists once i2c-dev is loaded.
        if not bus or not os.path.exists(bus):
            return None
        return FusionGPUDevice(bus, SUPPORTED_GPUS[sub], sub, zones)


class KeychronDevice(Device):
    """Keychron K6 on stock firmware: built-in effects only; each change is saved to flash."""
    streamable = False
    LABELS = {
        'static': 'Static', 'keystroke_light_up': 'Keystroke light up',
        'keystroke_dim': 'Keystroke dim', 'sparkle': 'Sparkle', 'rain': 'Rain',
        'random_colors': 'Random colors', 'breathing': 'Breathing',
        'spectrum_cycle': 'Spectrum cycle', 'ring_gradient': 'Ring gradient',
        'vertical_gradient': 'Vertical gradient', 'rainbow_wave': 'Rainbow wave',
        'around_edges': 'Around edges', 'keystroke_h_lines': 'Keystroke horizontal lines',
        'keystroke_tilted_lines': 'Keystroke tilted lines', 'keystroke_ripples': 'Keystroke ripples',
        'sequence': 'Sequence', 'wave_line': 'Wave line', 'tilted_lines': 'Tilted lines',
        'back_and_forth': 'Back and forth', 'off': 'Off',
    }
    COLORED = {'static', 'keystroke_light_up', 'keystroke_dim', 'sparkle', 'rain', 'breathing',
               'keystroke_h_lines', 'keystroke_tilted_lines', 'keystroke_ripples'}

    def __init__(self, path: str):
        self.key = 'keychron:k6'
        self.name = 'Keychron K6'
        self.kind = 'keyboard'
        self.led_count = 84
        self.location = path
        # The device node is recreated on every replug, even if it gets the same name.
        try:
            self.node_id = (path, os.stat(path).st_ctime_ns)
        except OSError:
            self.node_id = (path, 0)

    def hardware_effects(self):
        return [HwEffect(i, self.LABELS[i], i in self.COLORED, i not in ('static', 'off'),
                         i != 'off') for i in keychron.EFFECTS]

    def apply_hardware_effect(self, effect_id, color, speed, brightness):
        path = keychron.find_hidraw()          # hidraw number changes on replug
        if not path:
            raise OSError('Keychron K6 not connected')
        # 0 = slowest, 15 = fastest on the K6 (verified on the device; the old Sonix spec
        # says 0x0F is the longest cycle, which is the opposite).
        period = round(keychron.MAX_LEVEL * _frac(speed))
        bright = round(keychron.MAX_LEVEL * brightness / 100)
        # Effects without a user color draw in rainbow colors only with the 'random' flag
        # set; without it the K6 runs them in a single color (a red wave looks like flashing).
        rainbow = effect_id not in self.COLORED and effect_id not in ('static', 'off')
        # Reads the stored effect first: identical -> just restart it (no flash write).
        wrote = keychron.KeychronK6(path).ensure_effect(effect_id, hex_to_rgb(color), bright,
                                                        period, rainbow)
        log.info('%s: %s %s', self.name, 'wrote' if wrote else 'already set, restarted',
                 effect_id)

    @staticmethod
    def detect() -> 'KeychronDevice | None':
        path = keychron.find_hidraw()
        return KeychronDevice(path) if path else None


def sort_key(d: Device):
    t = TYPE_ORDER.index(d.kind) if d.kind in TYPE_ORDER else len(TYPE_ORDER)
    return t, d.name, d.key
