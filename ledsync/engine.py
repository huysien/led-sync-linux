# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 Huy Pham
"""Engine: decides, for every device, what it should be showing and keeps it that way.

Per device the *plan* is one of
- STREAM_SYNC: frames of the shared Sync effect (all such devices share one timestamp),
- STREAM_OWN:  frames of the device's own software effect,
- HARDWARE:    one of the device's built-in effects, written once (no CPU cost after).

Performance design
- Effects are evaluated once per frame per distinct parameter set (Sync: once for all).
- Each streamed device has its own writer thread holding only the *latest* frame
  ("latest wins"), so a slow bus (SMBus RAM, GPU I2C) drops stale frames instead of
  building a backlog or delaying faster devices.
- Per-device-type FPS caps and change detection: identical frames are not resent, except
  for a slow keepalive. A static color therefore costs almost nothing.
- Built-in effects are written once, after settings have been stable for a moment
  (longer for devices that save to flash), in a background thread.
"""
from __future__ import annotations

import logging
import os
import socket
import subprocess
import threading
import time
from dataclasses import dataclass

from .config import MODE_SOFTWARE, Config, DeviceSetting
from .devices import Device, FusionGPUDevice, KeychronDevice, OpenRGBDevice, sort_key
from .i18n import _
from .effects import EFFECTS_BY_ID, EffectParams, render_spatial, render_uniform
from .sdk import OpenRGBClient, SDKError

log = logging.getLogger(__name__)

STREAM_SYNC = 'sync'
STREAM_OWN = 'own'
HARDWARE = 'hardware'


@dataclass(frozen=True)
class Plan:
    kind: str                      # STREAM_SYNC | STREAM_OWN | HARDWARE
    hw: tuple | None = None        # (effect_id, color, speed, brightness) for HARDWARE

    @property
    def streaming(self) -> bool:
        return self.kind != HARDWARE


@dataclass
class DeviceStats:
    fps: float = 0.0
    write_ms: float = 0.0
    errors: int = 0
    state: str = 'idle'     # idle | active | error


class DeviceWorker(threading.Thread):
    def __init__(self, dev: Device, max_fps: int, keepalive: float, min_delta: int = 0):
        super().__init__(name=f'led-{dev.name}', daemon=True)
        self.dev = dev
        self.min_delta = min_delta
        self.min_interval = 1.0 / max(1, max_fps)
        self.keepalive = keepalive
        self.cond = threading.Condition()
        self.slot: list | None = None
        self.running = True
        self.stats = DeviceStats()
        self._sent = 0
        self._write_total = 0.0
        self._window_start = time.monotonic()

    def submit(self, colors: list):
        with self.cond:
            self.slot = colors
            self.cond.notify()

    def stop(self):
        with self.cond:
            self.running = False
            self.cond.notify()

    def run(self):
        last: list | None = None
        last_sent = 0.0
        consecutive_errors = 0
        while True:
            with self.cond:
                while self.running and self.slot is None:
                    self.cond.wait(timeout=1.0)
                    self._roll_stats()
                if not self.running:
                    return
            # Rate cap: wait out the interval, then take whatever frame is newest.
            wait = last_sent + self.min_interval - time.monotonic()
            if wait > 0:
                time.sleep(wait)
            with self.cond:
                colors, self.slot = self.slot, None
                if not self.running:
                    return
            if colors is None:
                continue
            now = time.monotonic()
            if now - last_sent < self.keepalive and last is not None and \
                    not self._changed(last, colors):
                continue
            t0 = time.perf_counter()
            try:
                self.dev.write(colors)
                consecutive_errors = 0
                self.stats.state = 'active'
            except Exception as e:  # noqa: BLE001 - device errors must not kill the loop
                consecutive_errors += 1
                self.stats.errors += 1
                if consecutive_errors in (1, 10, 100):
                    log.warning('%s: write failed (%s)', self.dev.name, e)
                if consecutive_errors >= 10:
                    self.stats.state = 'error'
                    time.sleep(1.0)
                continue
            self._write_total += time.perf_counter() - t0
            self._sent += 1
            last, last_sent = colors, now
            self._roll_stats()

    def _changed(self, a: list, b: list) -> bool:
        if len(a) != len(b):
            return True
        if self.min_delta <= 0:
            return a != b
        d = self.min_delta
        for x, y in zip(a, b):
            if abs(x[0] - y[0]) >= d or abs(x[1] - y[1]) >= d or abs(x[2] - y[2]) >= d:
                return True
        return False   # small drifts are caught up by the keepalive resend

    def _roll_stats(self):
        now = time.monotonic()
        dt = now - self._window_start
        if dt >= 1.0:
            self.stats.fps = self._sent / dt
            self.stats.write_ms = (self._write_total / self._sent * 1000) if self._sent else 0.0
            self._sent, self._write_total, self._window_start = 0, 0.0, now


class Engine:
    def __init__(self, cfg: Config):
        self.cfg = cfg
        self.client = OpenRGBClient(cfg.openrgb_host, cfg.openrgb_port)
        self.devices: list[Device] = []
        self.workers: dict[str, DeviceWorker] = {}
        self.plans: dict[str, Plan] = {}
        self.hw_applied: dict[str, tuple] = {}       # key -> hw tuple last written
        self.hw_pending: dict[str, tuple] = {}       # key -> (hw tuple, first seen)
        self.hw_inflight: set[str] = set()
        self.lock = threading.RLock()
        self.running = False
        self.thread: threading.Thread | None = None
        self._status: tuple[str, dict] = ('Starting', {})
        self.frame_ms = 0.0
        self.listeners: list = []     # callables notified when the device list changes
        self._epoch = time.monotonic()
        self._launched = False
        self.shadowed: list[str] = []   # OpenRGB devices replaced by a native driver

    # ---------------------------------------------------------------- public
    @property
    def status(self) -> str:
        """Translated at read time, so a language switch applies to a status set earlier."""
        text, args = self._status
        return _(text).format(**args)

    def _set_status(self, text: str, **args):
        self._status = (text, args)

    def start(self):
        try:   # before OpenRGB is (re)started, so its next detection skips them
            from .openrgb_setup import disable_native_detectors
            _, changed = disable_native_detectors()
            if changed:
                log.info('disabled OpenRGB detectors for natively driven hardware: %s', changed)
        except (OSError, ValueError):
            pass   # OpenRGB never ran yet; LED Sync still ignores its copies
        self.running = True
        self.thread = threading.Thread(target=self._loop, name='led-engine', daemon=True)
        self.thread.start()

    def stop(self):
        """Stop streaming and leave every streamed device on a sensible built-in effect."""
        self.running = False
        if self.thread:
            self.thread.join(timeout=3)
        with self.lock:
            streamed = list(self.workers)
            fallbacks = {k: self._fallback_hw(d) for k in streamed if (d := self._dev(k))}
            self._stop_workers()
            for key, hw in fallbacks.items():
                if hw:
                    self._apply_hw(self._dev(key), hw)
        self.client.close()

    def follows_sync(self, dev: Device) -> bool:
        if not dev.streamable:
            return False
        v = self.cfg.device(dev.key).follow_sync
        return self._default_follow(dev) if v is None else v

    def set_follow_sync(self, key: str, value: bool):
        self.cfg.device(key).follow_sync = value
        self.cfg.save()

    def set_sync(self, enabled: bool):
        self.cfg.sync_enabled = enabled
        self.cfg.save()

    def set_max_fps(self, kind: str, fps: int):
        with self.lock:
            self.cfg.max_fps[kind] = fps
            for w in self.workers.values():
                if w.dev.kind == kind:
                    w.min_interval = 1.0 / max(1, min(fps, self.cfg.fps))
        self.cfg.save()

    def restart_phase(self):
        """Restart effects from the beginning: streamed ones via the shared clock,
        built-in ones by writing them again."""
        self._epoch = time.monotonic()
        with self.lock:
            self.hw_applied.clear()

    def describe(self, dev: Device) -> str:
        """Short status line for the UI."""
        plan = self.plans.get(dev.key)
        if plan is None:
            return ''
        if plan.kind == HARDWARE:
            label = next((e.label for e in dev.hardware_effects() if e.id == plan.hw[0]),
                         plan.hw[0])
            mimic = (not dev.streamable and self.cfg.sync_enabled and
                     self.cfg.device(dev.key).mimic_sync)
            pending = '' if self.hw_applied.get(dev.key) == plan.hw else ' ' + _('(applying…)')
            text = _('Mimicking Sync: {effect}') if mimic else _('Built-in: {effect}')
            return text.format(effect=label) + pending
        w = self.workers.get(dev.key)
        head = _('Following Sync') if plan.kind == STREAM_SYNC else _('Software effect')
        if w is None:
            return head
        st = w.stats
        if st.state == 'error':
            return f'{head} · ' + _('write errors ({n})').format(n=st.errors)
        return f'{head} · ' + _('{fps} fps · {ms} ms').format(fps=f'{st.fps:.0f}', ms=f'{st.write_ms:.1f}')

    # --------------------------------------------------------------- planning
    def _dev(self, key: str) -> Device | None:
        return next((d for d in self.devices if d.key == key), None)

    def _default_follow(self, dev: Device) -> bool:
        # Two OpenRGB controllers on the same HID path are the same physical device
        # (e.g. G102 via HID++ and via the legacy G203 driver). Enable only the first.
        if dev.location:
            for other in self.devices:
                if other is dev:
                    break
                if other.location == dev.location and isinstance(other, OpenRGBDevice):
                    return False
        return dev.led_count > 0

    def _resolve_hw(self, dev: Device, effect: str, color: str, speed: int,
                    brightness: int) -> tuple | None:
        if effect not in {e.id for e in dev.hardware_effects()}:
            effect = dev.closest_hardware_effect('spectrum_cycle')
        if effect is None:
            return None
        return effect, color, speed, brightness

    def _hw_from_setting(self, dev: Device, s: DeviceSetting) -> tuple | None:
        h = s.hardware
        return self._resolve_hw(dev, h.effect, h.color, h.speed, h.brightness)

    def _closest_hw(self, dev: Device, p: EffectParams) -> tuple | None:
        eff = dev.closest_hardware_effect(p.effect)
        return self._resolve_hw(dev, eff or '', (p.colors or ['#ffffff'])[0], p.speed,
                                p.brightness)

    def _fallback_hw(self, dev: Device) -> tuple | None:
        """Built-in effect to leave a streamed device on when LED Sync quits."""
        s = self.cfg.device(dev.key)
        plan = self.plans.get(dev.key)
        if plan and plan.kind == STREAM_SYNC:
            return self._closest_hw(dev, self.cfg.sync)
        if s.mode == MODE_SOFTWARE:
            return self._closest_hw(dev, s.software)
        return self._hw_from_setting(dev, s)

    def _plan(self, dev: Device) -> Plan | None:
        cfg = self.cfg
        s = cfg.device(dev.key)
        if dev.streamable:
            if cfg.sync_enabled and self.follows_sync(dev):
                return Plan(STREAM_SYNC)
            if s.mode == MODE_SOFTWARE:
                return Plan(STREAM_OWN)
            hw = self._hw_from_setting(dev, s)
        elif cfg.sync_enabled and s.mimic_sync:
            hw = self._closest_hw(dev, cfg.sync)
        else:
            hw = self._hw_from_setting(dev, s)
        return Plan(HARDWARE, hw) if hw else None

    def _reconcile(self, now: float):
        with self.lock:
            for dev in self.devices:
                plan = self._plan(dev)
                if plan is None:
                    continue
                self.plans[dev.key] = plan
                if plan.streaming:
                    self.hw_pending.pop(dev.key, None)
                    self.hw_applied.pop(dev.key, None)
                    if dev.key not in self.workers:
                        self._start_worker(dev)
                    continue
                if dev.key in self.workers:
                    self._stop_worker(dev.key)
                if self.hw_applied.get(dev.key) == plan.hw or dev.key in self.hw_inflight:
                    continue
                # Debounce: wait until the settings stop changing (longer for devices
                # that write every change to flash).
                pend = self.hw_pending.get(dev.key)
                if pend is None or pend[0] != plan.hw:
                    self.hw_pending[dev.key] = (plan.hw, now)
                    continue
                if now - pend[1] < (0.3 if dev.streamable else 1.0):
                    continue
                self.hw_pending.pop(dev.key, None)
                self.hw_applied[dev.key] = plan.hw
                self.hw_inflight.add(dev.key)
                threading.Thread(target=self._apply_hw_bg, args=(dev, plan.hw),
                                 name=f'hw-{dev.name}', daemon=True).start()

    def _apply_hw(self, dev: Device, hw: tuple):
        try:
            dev.apply_hardware_effect(*hw)
        except Exception as e:  # noqa: BLE001
            log.warning('%s: built-in effect failed (%s)', dev.name, e)

    def _apply_hw_bg(self, dev: Device, hw: tuple):
        try:
            self._apply_hw(dev, hw)
        finally:
            with self.lock:
                self.hw_inflight.discard(dev.key)

    def _start_worker(self, dev: Device):
        try:
            dev.prepare()
        except Exception as e:  # noqa: BLE001
            log.warning('%s: prepare failed (%s)', dev.name, e)
            return
        fps = self.cfg.max_fps.get(dev.kind, self.cfg.max_fps.get('default', 30))
        delta = self.cfg.min_delta.get(dev.kind, self.cfg.min_delta.get('default', 0))
        w = DeviceWorker(dev, min(fps, self.cfg.fps), self.cfg.keepalive_seconds, delta)
        self.workers[dev.key] = w
        w.start()

    def _stop_worker(self, key: str):
        w = self.workers.pop(key)
        w.stop()
        w.join(timeout=1)
        try:
            w.dev.release()
        except Exception as e:  # noqa: BLE001
            log.warning('%s: release failed (%s)', w.dev.name, e)

    def _stop_workers(self):
        for key in list(self.workers):
            self._stop_worker(key)

    # ------------------------------------------------------------- OpenRGB
    def _notify(self):
        for fn in list(self.listeners):
            try:
                fn()
            except Exception:  # noqa: BLE001
                log.exception('listener failed')

    def _openrgb_up(self) -> bool:
        try:
            with socket.create_connection((self.cfg.openrgb_host, self.cfg.openrgb_port), 0.5):
                return True
        except OSError:
            return False

    def _launch_openrgb(self):
        if self._launched or not self.cfg.launch_openrgb:
            return
        if not os.path.exists(self.cfg.openrgb_appimage):
            self._set_status('OpenRGB AppImage not found')
            return
        self._launched = True
        self._set_status('Starting OpenRGB…')
        subprocess.Popen([self.cfg.openrgb_appimage, '--server', '--noautoconnect'],
                         stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                         start_new_session=True)

    def _connect_and_scan(self):
        with self.lock:
            self._stop_workers()
            self.client.close()
            if not self._openrgb_up():
                self._launch_openrgb()
                raise SDKError('OpenRGB server not reachable')
            self.client.connect()
            ctrls = self.client.controllers()
            devs: list[Device] = [OpenRGBDevice(self.client, c) for c in ctrls]
            # Native drivers take precedence over OpenRGB's (broken) ones for the same
            # hardware; drop OpenRGB's copy so two drivers never fight over a device.
            gpu = FusionGPUDevice.detect(self.cfg.gpu_direct_zones)
            if gpu:
                devs = [d for d in devs if not (d.kind == 'gpu' and 'AMDGPU' in d.location)]
                devs.append(gpu)
            kb = KeychronDevice.detect()
            if kb:
                devs = [d for d in devs if 'Keychron' not in d.name]
                devs.append(kb)
            kept = {d.key for d in devs}
            self.shadowed = [c.name for c in ctrls if c.key not in kept]
            devs.sort(key=sort_key)
            self.devices = devs
            self.plans.clear()
            # Freshly detected controllers may have been reset: write built-ins again,
            # except flash-saving devices, which keep their state across rescans.
            for d in devs:
                if d.streamable:
                    self.hw_applied.pop(d.key, None)
            self._set_status('Connected to OpenRGB · {n} devices', n=len(devs))
        self._notify()

    # ------------------------------------------------------------ main loop
    def _loop(self):
        next_scan = 0.0
        next_drain = 0.0
        while self.running:
            now = time.monotonic()
            if not self.client.connected:
                if now >= next_scan:
                    try:
                        self._connect_and_scan()
                    except (OSError, SDKError) as e:
                        log.info('OpenRGB not ready: %s', e)
                        if self._status[0] not in ('Starting OpenRGB…', 'OpenRGB AppImage not found'):
                            self._set_status('Waiting for OpenRGB…')
                        next_scan = now + 3.0
                        self._notify()
                time.sleep(0.2)
                continue

            if now >= next_drain:
                self.client.drain()
                next_drain = now + 1.0
                if self.client.list_changed.is_set():
                    time.sleep(1.0)   # let OpenRGB finish (re)detection
                    try:
                        self._connect_and_scan()
                    except (OSError, SDKError) as e:
                        log.info('rescan failed: %s', e)
                    continue

            self._reconcile(now)
            t_frame = time.perf_counter()
            self._render_frame(now - self._epoch)
            self.frame_ms = (time.perf_counter() - t_frame) * 1000

            delay = 1.0 / max(1, self.cfg.fps) - (time.monotonic() - now)
            if delay > 0:
                time.sleep(delay)

    def _render_frame(self, t: float):
        with self.lock:
            if not self.workers:
                return
            sync_devs, own = [], []
            for k, w in self.workers.items():
                kind = self.plans.get(k, Plan(HARDWARE)).kind
                (sync_devs if kind == STREAM_SYNC else own).append(w.dev)
            self._render_group(self.cfg.sync, t, sync_devs)
            for d in own:
                self._render_group(self.cfg.device(d.key).software, t, [d])

    def _render_group(self, p: EffectParams, t: float, devs: list[Device]):
        if not devs:
            return
        info = EFFECTS_BY_ID.get(p.effect)
        if info and info.spatial:
            devs = sorted(devs, key=sort_key)
            n = len(devs)
            for i, d in enumerate(devs):
                cnt = max(1, d.led_count)
                pos = [(i + j / cnt) / n for j in range(cnt)]
                self.workers[d.key].submit(render_spatial(p, t, pos))
        else:
            c = render_uniform(p, t)
            for d in devs:
                self.workers[d.key].submit([c] * max(1, d.led_count))
