# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 Huy Pham
"""Keep OpenRGB's own drivers away from hardware LED Sync drives natively.

OpenRGB 1.1's drivers misbehave on these devices (RX 9070 XT GAMING OC: blanks/mis-zones
it; Keychron K6: leaves it in "Custom" = LEDs off after a replug). Only detectors for
hardware actually present on this machine are touched.
"""
from __future__ import annotations

import json
import os

from .devices import SUPPORTED_GPUS
from .gpu_i2c import pci_subsystem
from .keychron import find_hidraw

OPENRGB_CONFIG = os.path.expanduser('~/.config/OpenRGB/OpenRGB.json')


def native_detectors() -> list[str]:
    names = []
    sub = pci_subsystem()
    if sub in SUPPORTED_GPUS:
        names.append(SUPPORTED_GPUS[sub])
    if find_hidraw():
        names.append('Keychron Gaming Keyboard 1')
    return names


def disable_native_detectors(path: str = OPENRGB_CONFIG) -> tuple[list[str], list[str]]:
    """Returns (relevant detector names, names newly disabled). Raises OSError/ValueError
    if OpenRGB's config doesn't exist yet."""
    with open(path) as f:
        cfg = json.load(f)
    det = cfg.setdefault('Detectors', {}).setdefault('detectors', {})
    names = native_detectors()
    changed = [n for n in names if det.get(n) is not False]
    if changed:
        for n in changed:
            det[n] = False
        with open(path + '.tmp', 'w') as f:
            json.dump(cfg, f, indent=4)
        os.replace(path + '.tmp', path)
    return names, changed
