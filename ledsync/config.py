# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 Huy Pham
"""Persistent settings in ~/.config/led-sync/config.json."""
from __future__ import annotations

import json
import os
import threading
from dataclasses import asdict, dataclass, field, fields

from .effects import EffectParams

CONFIG_DIR = os.path.join(os.environ.get('XDG_CONFIG_HOME', os.path.expanduser('~/.config')),
                          'led-sync')
CONFIG_PATH = os.path.join(CONFIG_DIR, 'config.json')
_save_lock = threading.Lock()


def _from_dict(cls, d: dict):
    """Build a settings dataclass from saved data, ignoring keys this version doesn't know
    (a config written by a newer LED Sync must not stop an older one from starting)."""
    known = {f.name for f in fields(cls)}
    return cls(**{**asdict(cls()), **{k: v for k, v in d.items() if k in known}})

# DeviceSetting.mode values
MODE_HARDWARE = 'hardware'   # the device's own built-in effect (no CPU cost)
MODE_SOFTWARE = 'software'   # LED Sync renders an effect just for this device


@dataclass
class HardwareParams:
    effect: str = ''              # device-specific built-in effect id ('' = closest to cycle)
    color: str = '#ff0000'
    speed: int = 20
    brightness: int = 100


@dataclass
class DeviceSetting:
    # None = default rule (on for streamable devices that aren't duplicates).
    follow_sync: bool | None = None
    mode: str = MODE_HARDWARE
    software: EffectParams = field(default_factory=EffectParams)
    hardware: HardwareParams = field(default_factory=HardwareParams)
    # Devices that can't stream: while Sync is on, switch to the built-in effect closest
    # to the Sync effect (written once per change).
    mimic_sync: bool = True

    @classmethod
    def from_dict(cls, d: dict) -> 'DeviceSetting':
        s = cls()
        if 'follow_sync' in d:
            s.follow_sync = d['follow_sync']
        if d.get('mode') in (MODE_HARDWARE, MODE_SOFTWARE):
            s.mode = d['mode']
        if isinstance(d.get('software'), dict):
            s.software = _from_dict(EffectParams, d['software'])
        if isinstance(d.get('hardware'), dict):
            s.hardware = _from_dict(HardwareParams, d['hardware'])
        if 'mimic_sync' in d:
            s.mimic_sync = bool(d['mimic_sync'])
        return s


@dataclass
class Config:
    language: str = 'auto'       # 'auto' (system), 'en', 'vi', … see i18n.LANGUAGES
    sync_enabled: bool = True
    lights_enabled: bool = True  # False: every device off (`led-sync off`)
    sync: EffectParams = field(default_factory=EffectParams)
    fps: int = 30
    devices: dict[str, DeviceSetting] = field(default_factory=dict)
    openrgb_host: str = '127.0.0.1'
    openrgb_port: int = 6742
    # OpenRGB to start when no server is running: '' = find it (see openrgb_runtime),
    # or a path to an executable / AppImage.
    openrgb_command: str = ''
    launch_openrgb: bool = True
    # Resizable OpenRGB zones (e.g. ARGB headers): device key -> {zone name: LED count}.
    # Kept here so they survive an OpenRGB reinstall; applied on every connect.
    zone_sizes: dict[str, dict[str, int]] = field(default_factory=dict)
    # Per-device-type frame-rate caps; slow buses (SMBus RAM, GPU I2C) get lower caps.
    max_fps: dict[str, int] = field(default_factory=lambda: {
        'dram': 20, 'gpu': 10, 'motherboard': 60, 'keyboard': 30, 'mouse': 30, 'default': 30})
    # Skip a frame unless some channel changed by at least this much (0 = send every change).
    # The GPU's I2C writes busy-poll in the amdgpu driver (~9 ms CPU per 64-byte packet,
    # shorter packets are rejected by the MCU), so it gets a coarser threshold.
    min_delta: dict[str, int] = field(default_factory=lambda: {'gpu': 6, 'default': 0})
    gpu_direct_zones: list[int] = field(default_factory=lambda: [2])
    keepalive_seconds: float = 2.0

    def device(self, key: str) -> DeviceSetting:
        s = self.devices.get(key)
        if s is None:
            s = self.devices[key] = DeviceSetting()
        return s

    @classmethod
    def load(cls) -> 'Config':
        cfg = cls()
        try:
            with open(CONFIG_PATH) as f:
                raw = json.load(f)
        except (OSError, ValueError):
            return cfg
        # v1 -> v2: 'effect' became 'sync'; devices were plain booleans.
        if 'effect' in raw and 'sync' not in raw:
            raw['sync'] = raw.pop('effect')
        # <= 1.1: fixed AppImage path. Keep it only if it points somewhere real.
        old = raw.pop('openrgb_appimage', None)
        if old and 'openrgb_command' not in raw and os.path.exists(os.path.expanduser(old)):
            raw['openrgb_command'] = old
        for k, v in raw.items():
            if k == 'sync' and isinstance(v, dict):
                cfg.sync = _from_dict(EffectParams, v)
            elif k == 'devices' and isinstance(v, dict):
                for key, dv in v.items():
                    if isinstance(dv, bool):
                        cfg.devices[key] = DeviceSetting(follow_sync=dv)
                    elif isinstance(dv, dict):
                        cfg.devices[key] = DeviceSetting.from_dict(dv)
            elif k in ('max_fps', 'min_delta') and isinstance(v, dict):
                getattr(cfg, k).update(v)
            elif hasattr(cfg, k):
                setattr(cfg, k, v)
        return cfg

    def save(self):
        with _save_lock:
            data = asdict(self)
            os.makedirs(CONFIG_DIR, exist_ok=True)
            tmp = CONFIG_PATH + '.tmp'
            with open(tmp, 'w') as f:
                json.dump(data, f, indent=2, ensure_ascii=False)
            os.replace(tmp, CONFIG_PATH)
