# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 Huy Pham
"""Effects are pure functions of time (and LED position), so every device that renders the
same timestamp shows the same color. That is what keeps devices in sync, independent of
how fast each device accepts updates.
"""
from __future__ import annotations

import colorsys
import math
from dataclasses import dataclass, field

RGB = tuple[int, int, int]


def hex_to_rgb(s: str) -> RGB:
    s = s.lstrip('#')
    return int(s[0:2], 16), int(s[2:4], 16), int(s[4:6], 16)


def rgb_to_hex(c: RGB) -> str:
    return '#%02x%02x%02x' % c


def _hsv(h: float, s: float = 1.0, v: float = 1.0) -> RGB:
    r, g, b = colorsys.hsv_to_rgb(h % 1.0, s, v)
    return int(r * 255 + 0.5), int(g * 255 + 0.5), int(b * 255 + 0.5)


def _scale(c: RGB, k: float) -> RGB:
    return int(c[0] * k + 0.5), int(c[1] * k + 0.5), int(c[2] * k + 0.5)


def _lerp(a: RGB, b: RGB, t: float) -> RGB:
    return (int(a[0] + (b[0] - a[0]) * t + 0.5), int(a[1] + (b[1] - a[1]) * t + 0.5),
            int(a[2] + (b[2] - a[2]) * t + 0.5))


def period_seconds(speed: int, slow: float = 60.0, fast: float = 1.0) -> float:
    """Map speed 1..100 to a cycle period between `slow` and `fast` seconds, log-scaled so
    the slow end has fine control."""
    s = min(max(speed, 1), 100)
    return slow * (fast / slow) ** ((s - 1) / 99)


@dataclass
class EffectParams:
    effect: str = 'spectrum_cycle'
    colors: list[str] = field(default_factory=lambda: ['#ff0000', '#0000ff'])
    speed: int = 20
    brightness: int = 100
    wave_size: int = 24        # rainbow wave: LEDs per full rainbow (about one fan)


@dataclass(frozen=True)
class EffectInfo:
    id: str
    label: str
    n_colors: int      # how many user colors it uses (0 = none)
    uses_speed: bool
    spatial: bool      # color depends on LED position
    # Period range for speed 1 (slow) .. 100 (fast), in seconds, chosen per effect: a
    # breath, a flash, a full spectrum, one color of a color shift, one wave step.
    slow: float = 60.0
    fast: float = 1.0
    # In Sync, run each device's own built-in version instead of streaming: the firmware
    # knows its LED layout, which LED Sync doesn't (true for rainbow waves).
    native: bool = False


EFFECTS = [
    EffectInfo('static', 'Static color', 1, False, False),
    EffectInfo('breathing', 'Breathing', 1, True, False, slow=10.0, fast=1.5),
    EffectInfo('flashing', 'Flashing', 1, True, False, slow=3.0, fast=0.25),
    EffectInfo('spectrum_cycle', 'Spectrum cycle (one color at a time)', 0, True, False,
               slow=60.0, fast=1.5),
    EffectInfo('color_shift', 'Color shift (between chosen colors)', 4, True, False,
               slow=15.0, fast=0.6),
    EffectInfo('rainbow_wave', 'Rainbow wave', 0, True, True, slow=30.0, fast=1.0, native=True),
    EffectInfo('off', 'Off', 0, False, False),
]
EFFECTS_BY_ID = {e.id: e for e in EFFECTS}

FLASH_ON = 0.35        # fraction of a flashing period the light is on


def _period(p: EffectParams) -> float:
    info = EFFECTS_BY_ID.get(p.effect)
    return period_seconds(p.speed, info.slow, info.fast) if info else period_seconds(p.speed)


def render_uniform(p: EffectParams, t: float) -> RGB:
    """Color for effects where every LED has the same color."""
    k = p.brightness / 100.0
    cols = [hex_to_rgb(c) for c in (p.colors or ['#ffffff'])]
    e = p.effect
    if e == 'off':
        return 0, 0, 0
    if e == 'static':
        return _scale(cols[0], k)
    per = _period(p)
    if e == 'breathing':
        phase = (t / per) % 1.0
        v = 0.5 - 0.5 * math.cos(2 * math.pi * phase)
        return _scale(cols[0], k * v * v)  # squared: perceptually smoother fade
    if e == 'flashing':
        on = ((t / per) % 1.0) < FLASH_ON
        return _scale(cols[0], k) if on else (0, 0, 0)
    if e == 'spectrum_cycle':
        return _hsv(t / per, 1.0, k)
    if e == 'color_shift':
        n = len(cols)
        if n == 1:
            return _scale(cols[0], k)
        x = (t / per) % n          # `per` = time spent on each color (hold + fade)
        i = int(x)
        f = x - i
        f = f * f * (3 - 2 * f)  # smoothstep: linger a bit on each chosen color
        return _scale(_lerp(cols[i], cols[(i + 1) % n], f), k)
    return _scale(cols[0], k)


def render_spatial(p: EffectParams, t: float, led_index: list[int]) -> list[RGB]:
    """Per-LED colors. `led_index` is each LED's position within its own strip/zone (0, 1,
    2, …), so the wave runs along every fan, header or stick with the same length and phase,
    whatever the device; LEDs a header doesn't really have are simply never seen."""
    k = p.brightness / 100.0
    if p.effect == 'rainbow_wave':
        base = t / _period(p)
        size = max(2, p.wave_size)
        return [_hsv(base - i / size, 1.0, k) for i in led_index]
    c = render_uniform(p, t)
    return [c] * len(led_index)
