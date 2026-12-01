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

from . import logitech, openrgb_runtime
from .config import MODE_SOFTWARE, Config, DeviceSetting
from .openrgb_setup import disable_native_detectors
from .devices import Device, FusionGPUDevice, KeychronDevice, OpenRGBDevice, sort_key
from .i18n import _
from .effects import EFFECTS_BY_ID, EffectParams, render_spatial, render_uniform
from .sdk import OpenRGBClient, SDKError

log = logging.getLogger(__name__)

# LED count given to resizable zones (ARGB headers) left at 0: enough for ~5 daisy-chained
# fans; LEDs that don't exist are ignored.
DEFAULT_ZONE_LEDS = 120

STREAM_SYNC = 'sync'
STREAM_OWN = 'own'
HARDWARE = 'hardware'
STREAM_BLACK = 'black'   # lights off on a device with no 'Off' mode: hold a black frame


@dataclass(frozen=True)
class Plan:
    kind: str                      # STREAM_SYNC | STREAM_OWN | STREAM_BLACK | HARDWARE
    hw: tuple | None = None        # (effect_id, color, speed, brightness) for HARDWARE
    via_sync: bool = False         # HARDWARE chosen to follow a 'native' Sync effect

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
        for x, y in zip(a, b):
            # Relative threshold: full steps when bright, single steps when dim, so slow
            # fades near black (breathing) don't jump in visible notches.
            d = max(1, min(self.min_delta, max(max(x), max(y)) // 16))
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
        self.shadowed: list[str] = []   # OpenRGB devices replaced by a native driver
        # OpenRGB server management
        self.openrgb: tuple | None = None          # (cmd, env, description) if installed
        self.openrgb_devices: list[Device] = []
        self.native_devices: list[Device] = []
        self._server: subprocess.Popen | None = None
        self._next_launch = 0.0
        self._rescan = threading.Event()
        self._prepare_retry: dict[str, float] = {}   # key -> earliest next attempt
        self.paused = False      # lights_off() until lights_on(): don't touch devices
        self._onboard_checked: set[tuple] = set()

    # ---------------------------------------------------------------- public
    @property
    def status(self) -> str:
        """Translated at read time, so a language switch applies to a status set earlier."""
        text, args = self._status
        return _(text).format(**args)

    def _set_status(self, text: str, **args):
        self._status = (text, args)

    def start(self):
        self._disable_native_detectors()   # before OpenRGB starts, so it skips them
        self.locate_openrgb()
        self.running = True
        self.thread = threading.Thread(target=self._loop, name='led-engine', daemon=True)
        self.thread.start()

    # Devices that can stay powered while the PC is off or asleep: motherboard RGB/ARGB
    # headers (5 V standby) and what hangs off them, and RAM, which keeps power in suspend
    # (S3) to hold its contents (it loses it at shutdown). The GPU loses power in both.
    STANDBY_KINDS = ('motherboard', 'ledstrip', 'cooler', 'case', 'dram')

    def lights_off(self):
        """Before shutdown/sleep/logout: stop streaming and blank the devices that would
        otherwise stay lit on standby power (frozen on the last streamed color)."""
        with self.lock:
            self.paused = True
            self._stop_workers()
            for dev in self.devices:
                if dev.kind not in self.STANDBY_KINDS:
                    continue
                try:
                    off = self._off_effect(dev)
                    if off is not None:
                        dev.apply_hardware_effect(off, '#000000', 1, 0)
                    elif dev.streamable:
                        # No 'Off' mode (e.g. IT5711): Direct mode holds the last frame, so
                        # make that frame black.
                        dev.prepare()
                        dev.write([(0, 0, 0)] * max(1, dev.led_count))
                        dev.release()
                    log.info('%s: lights off', dev.name)
                except Exception as e:  # noqa: BLE001
                    log.warning('%s: could not turn off (%s)', dev.name, e)
                self.hw_applied.pop(dev.key, None)
        time.sleep(0.3)   # let OpenRGB push the last writes before we're gone

    def lights_on(self):
        """After resume (or a cancelled shutdown/logout): carry on where we left off."""
        with self.lock:
            self.hw_applied.clear()
            self.paused = False
        self._epoch = time.monotonic()
        self.request_rescan()   # devices may have been reset while asleep

    def stop(self, lights_off: bool = False):
        """Stop streaming. Normally leave every streamed device on a sensible built-in
        effect; with lights_off (shutdown/logout), blank the standby-powered ones."""
        self.running = False
        if self.thread:
            self.thread.join(timeout=3)
        if lights_off:
            if not self.paused:
                self.lights_off()
            self.client.close()
            return
        with self.lock:
            streamed = list(self.workers)
            fallbacks = {k: self._fallback_hw(d) for k in streamed if (d := self._dev(k))}
            self._stop_workers()
            for key, hw in fallbacks.items():
                if hw:
                    self._apply_hw(self._dev(key), hw)
        self.client.close()

    def stop_own_server(self):
        """Stop the OpenRGB server this engine launched, if any (one-shot CLI runs).
        Devices keep showing what they were last set to."""
        if self._server is not None and self._server.poll() is None:
            self._server.terminate()
            try:
                self._server.wait(timeout=5)
            except subprocess.TimeoutExpired:
                self._server.kill()
        self._server = None

    # --- OpenRGB installation state (used by the setup assistant)
    def locate_openrgb(self):
        self.openrgb = openrgb_runtime.find_openrgb(self.cfg.openrgb_command)
        return self.openrgb

    @property
    def openrgb_connected(self) -> bool:
        return self.client.connected

    def request_rescan(self):
        """Re-read OpenRGB's device list soon (e.g. after zone resizes or setup)."""
        self._rescan.set()

    def restart_openrgb(self):
        """After setup (new udev rules, i2c-dev): restart our server so it can see devices."""
        self._restart_own_server()
        self._next_launch = 0.0
        self.request_rescan()

    def set_zone_size(self, key: str, zone: str, size: int):
        self.cfg.zone_sizes.setdefault(key, {})[zone] = size
        self.cfg.save()
        self.request_rescan()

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

    def set_lights(self, enabled: bool):
        """Lights on/off for every device (e.g. `led-sync off` over SSH). Off is a plan
        like any other, so it also covers devices that show up or reset later (hotplug,
        resume) and is kept across restarts."""
        self.cfg.lights_enabled = enabled
        self.cfg.save()
        self._epoch = time.monotonic()

    @staticmethod
    def _off_effect(dev: Device) -> str | None:
        return next((e.id for e in dev.hardware_effects() if e.label.lower() == 'off'), None)

    def settled(self) -> bool:
        """Every device runs its planned effect (built-ins written, streams started)."""
        with self.lock:
            for dev in self.devices:
                plan = self.plans.get(dev.key)
                if plan is None:
                    continue
                if plan.streaming:
                    w = self.workers.get(dev.key)
                    if w is None or w.stats.state == 'idle':   # nothing written yet
                        return False
                elif self.hw_applied.get(dev.key) != plan.hw or dev.key in self.hw_inflight:
                    return False
            return True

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
        if not self.cfg.lights_enabled:
            return _('Lights off')
        if plan.kind == HARDWARE:
            label = next((e.label for e in dev.hardware_effects() if e.id == plan.hw[0]),
                         plan.hw[0])
            mimic = (not dev.streamable and self.cfg.sync_enabled and
                     self.cfg.device(dev.key).mimic_sync)
            pending = '' if self.hw_applied.get(dev.key) == plan.hw else ' ' + _('(applying…)')
            if plan.via_sync:
                text = _('Following Sync') + ' · ' + _('built-in {effect}')
            elif mimic:
                text = _('Mimicking Sync: {effect}')
            else:
                text = _('Built-in: {effect}')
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

    # Built-in rainbow waves mostly ignore speed (tested: GPU Wave, ENE RAM Rainbow and the
    # IT5711's Wave 1-4 run at their own pace), so the few devices that do honor it (mouse,
    # Keychron) get a middle speed that roughly matches the rest; the UI hides the slider.
    NATIVE_SPEED = 50

    def _closest_hw(self, dev: Device, p: EffectParams) -> tuple | None:
        eff = dev.closest_hardware_effect(p.effect)
        info = EFFECTS_BY_ID.get(p.effect)
        speed = self.NATIVE_SPEED if info and info.native else p.speed
        return self._resolve_hw(dev, eff or '', (p.colors or ['#ffffff'])[0], speed,
                                p.brightness)

    def _fallback_hw(self, dev: Device) -> tuple | None:
        """Built-in effect to leave a streamed device on when LED Sync quits."""
        if not self.cfg.lights_enabled:
            off = self._off_effect(dev)
            return (off, '#000000', 1, 0) if off else None   # else the black frame stays
        s = self.cfg.device(dev.key)
        plan = self.plans.get(dev.key)
        if plan and plan.kind == STREAM_SYNC:
            return self._closest_hw(dev, self.cfg.sync)
        if s.mode == MODE_SOFTWARE:
            return self._closest_hw(dev, s.software)
        return self._hw_from_setting(dev, s)

    def _plan(self, dev: Device) -> Plan | None:
        cfg = self.cfg
        if not cfg.lights_enabled:
            off = self._off_effect(dev)
            if off is not None:
                return Plan(HARDWARE, (off, '#000000', 1, 0))
            return Plan(STREAM_BLACK) if dev.streamable else None
        s = cfg.device(dev.key)
        if dev.streamable:
            if cfg.sync_enabled and self.follows_sync(dev):
                info = EFFECTS_BY_ID.get(cfg.sync.effect)
                if info and info.native and dev.native_sync_effects:
                    # e.g. rainbow wave: every device's firmware draws its own, along its
                    # real LED layout; LED Sync just picks it and sets speed/brightness.
                    hw = self._closest_hw(dev, cfg.sync)
                    if hw:
                        return Plan(HARDWARE, hw, via_sync=True)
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
                    if dev.key not in self.workers and self._can_start(dev, now):
                        self._start_worker(dev, now)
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

    def _can_start(self, dev: Device, now: float) -> bool:
        if isinstance(dev, OpenRGBDevice) and not self.client.connected:
            return False
        return now >= self._prepare_retry.get(dev.key, 0.0)

    def _start_worker(self, dev: Device, now: float = 0.0):
        try:
            dev.prepare()
        except Exception as e:  # noqa: BLE001
            log.warning('%s: prepare failed (%s), retrying in 5 s', dev.name, e)
            self._prepare_retry[dev.key] = (now or time.monotonic()) + 5.0
            return
        self._prepare_retry.pop(dev.key, None)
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

    def _disable_native_detectors(self) -> list[str]:
        try:
            _names, changed = disable_native_detectors()
        except (OSError, ValueError):
            return []   # OpenRGB never ran yet; LED Sync still ignores its copies
        if changed:
            log.info('disabled OpenRGB detectors for natively driven hardware: %s', changed)
        return changed

    def _launch_openrgb(self, now: float):
        if not self.cfg.launch_openrgb or now < self._next_launch:
            return
        if self._server is not None and self._server.poll() is None:
            return   # ours is still starting up
        if self.openrgb is None and self.locate_openrgb() is None:
            self._set_status('OpenRGB is not installed')
            self._next_launch = now + 10.0
            return
        cmd, env, desc = self.openrgb
        log.info('starting OpenRGB server: %s', desc)
        self._set_status('Starting OpenRGB…')
        try:
            self._server = openrgb_runtime.start_server(cmd, env)
        except OSError as e:
            log.warning('could not start OpenRGB (%s)', e)
            self.openrgb = None
        self._next_launch = now + 20.0   # detection takes a while; don't pile up servers

    def _restart_own_server(self):
        if self._server is not None and self._server.poll() is None:
            log.info('restarting OpenRGB so its detector changes take effect')
            self._drop_openrgb()   # its devices go away with it; don't write to them
            self._server.terminate()
            try:
                self._server.wait(timeout=5)
            except subprocess.TimeoutExpired:
                self._server.kill()
            self._server = None
            self._next_launch = 0.0

    def _apply_zone_sizes(self, ctrls) -> bool:
        """Resize OpenRGB zones (e.g. ARGB headers) to the counts saved in LED Sync's config,
        so they survive an OpenRGB reinstall. Returns True if anything changed.

        Addressable headers can't report how many LEDs are attached (the IT5711 only stores
        a length bucket the software sets), and OpenRGB starts them at 0, which leaves fans
        dark. Extra LEDs are harmless, so a header still at 0 that the user never set gets
        DEFAULT_ZONE_LEDS. An explicit 0 in the config is respected."""
        changed = False
        for c in ctrls:
            sizes = self.cfg.zone_sizes.get(c.key, {})
            for zi, z in enumerate(c.zones):
                want = sizes.get(z.name)
                if want is None and z.leds_count == 0 and z.leds_max > z.leds_min:
                    want = min(DEFAULT_ZONE_LEDS, z.leds_max)
                if want is not None and z.leds_min <= want <= z.leds_max and want != z.leds_count:
                    self.client.resize_zone(c.index, zi, want)
                    changed = True
        return changed

    def _rebuild_device_list(self):
        native = {d.key for d in self.native_devices}
        devs: list[Device] = list(self.native_devices)
        kb_native = any(isinstance(d, KeychronDevice) for d in self.native_devices)
        gpu_native = any(isinstance(d, FusionGPUDevice) for d in self.native_devices)
        keep = self._dedupe(self.openrgb_devices)
        for d in self.openrgb_devices:
            # Native drivers take precedence over OpenRGB's (broken) ones for the same
            # hardware; drop OpenRGB's copy so two drivers never fight over a device.
            if gpu_native and d.kind == 'gpu' and 'AMDGPU' in d.location:
                continue
            if kb_native and 'Keychron' in d.name:
                continue
            if d.key not in keep:
                continue
            devs.append(d)
        kept = {d.key for d in devs}
        self.shadowed = [d.name for d in self.openrgb_devices if d.key not in kept]
        devs.sort(key=sort_key)
        for key in [k for k in self.workers if k not in kept]:
            self._stop_worker(key)
        self.devices = devs
        for key in [k for k in self.plans if k not in kept]:
            del self.plans[key]
        n_rgb = len([d for d in devs if d.key not in native])
        if self.client.connected:
            self._set_status('Connected to OpenRGB · {n} devices', n=len(devs))
        elif not n_rgb and self._status[0] == 'Starting':
            self._set_status('Waiting for OpenRGB…')

    # OpenRGB drivers that, when they take direct LED control, also change how the device
    # itself behaves. Logitech's HID++ 2.0 driver switches the mouse to host mode, so the
    # DPI button stops working (G Hub would handle it); the legacy per-model driver for the
    # same mouse leaves the firmware in onboard mode.
    INTRUSIVE_DRIVERS = ('Logitech HID++ 2.0 Device',)

    def _dedupe(self, devs: list[Device]) -> set[str]:
        """One physical device can be exposed by two OpenRGB drivers on the same HID path
        (e.g. G102 via HID++ and via the legacy G203 driver). Keep exactly one, so the
        other one is never written to, preferring drivers that don't take over the device."""
        groups: dict[str, list[Device]] = {}
        for d in devs:
            loc = d.location if d.location.startswith('HID:') else d.key
            groups.setdefault(loc, []).append(d)
        keep = set()
        for group in groups.values():
            best = min(group, key=lambda d: (
                getattr(getattr(d, 'ctrl', None), 'description', '') in self.INTRUSIVE_DRIVERS,
                group.index(d)))
            keep.add(best.key)
            for d in group:
                if d is not best and d.ctrl.description in self.INTRUSIVE_DRIVERS:
                    self._restore_onboard(d)
                    # The HID++ driver reads the product name from the device itself (the
                    # legacy driver uses a fixed model name: a G102 shows up as "G203").
                    best.name = d.ctrl.name
                    # Its built-in effects work (the legacy driver's don't animate).
                    best.set_hw_twin(d)
        return keep

    def _restore_onboard(self, dev: Device):
        """Undo a host-mode switch the skipped HID++ driver may have left (once per
        connection of the device), so the mouse's own buttons (DPI) work again."""
        mark = (dev.location, dev.ctrl.serial)
        if mark in self._onboard_checked:
            return
        self._onboard_checked.add(mark)
        try:
            switched = logitech.ensure_onboard_mode(dev.location)
        except OSError as e:
            log.info('%s: could not check onboard mode (%s)', dev.name, e)
            return
        if switched:
            log.info('%s: switched back to onboard mode (DPI button handled by the mouse)',
                     dev.name)

    def _scan_native(self) -> bool:
        """Detect hot-plugged natively driven devices. Returns True if the set changed."""
        found: list[Device] = []
        gpu = FusionGPUDevice.detect(self.cfg.gpu_direct_zones)
        if gpu:
            found.append(gpu)
        kb = KeychronDevice.detect()
        if kb:
            found.append(kb)
        old = {d.key: d for d in self.native_devices}
        new = {d.key: d for d in found}
        changed = old.keys() != new.keys()
        for key, d in new.items():
            o = old.get(key)
            if o is None or getattr(o, 'node_id', o.location) != getattr(d, 'node_id', d.location):
                changed = True
                # (Re)connected: check and, if needed, rewrite its built-in effect.
                self.hw_applied.pop(key, None)
                log.info('%s connected at %s', d.name, d.location)
            else:
                new[key] = o   # keep the instance (open handles, worker)
        if changed:
            with self.lock:
                self.native_devices = list(new.values())
                self._rebuild_device_list()
        return changed

    def _connect_openrgb(self):
        with self.lock:
            for d in self.openrgb_devices:
                if d.key in self.workers:
                    self._stop_worker(d.key)
            self.openrgb_devices = []
            self.client.close()
            self.client.connect()
            ctrls = self.client.controllers()
            if self._apply_zone_sizes(ctrls):
                time.sleep(0.5)
                ctrls = self.client.controllers()
            self.openrgb_devices = [OpenRGBDevice(self.client, c) for c in ctrls]
            # Freshly detected controllers may have been reset: write built-ins again.
            for d in self.openrgb_devices:
                self.hw_applied.pop(d.key, None)
            self._rebuild_device_list()
        if self._disable_native_detectors() and self.shadowed:
            # First run on this machine: OpenRGB just created its config with its own
            # drivers for our natively driven hardware enabled. Restart it once (if we own
            # it) so it stops touching them.
            self._restart_own_server()

    def _drop_openrgb(self):
        with self.lock:
            self.client.close()
            self.openrgb_devices = []
            self._rebuild_device_list()

    # ------------------------------------------------------------ main loop
    def _loop(self):
        next_scan = 0.0
        next_native = 0.0
        next_drain = 0.0
        while self.running:
            now = time.monotonic()
            if self.paused:
                time.sleep(0.2)
                continue
            if now >= next_native:
                next_native = now + 3.0
                if self._scan_native():
                    self._notify()

            if not self.client.connected and (now >= next_scan or self._rescan.is_set()):
                self._rescan.clear()
                next_scan = now + 3.0
                if self._openrgb_up():
                    try:
                        self._connect_openrgb()
                        self._notify()
                    except (OSError, SDKError) as e:
                        log.info('OpenRGB not ready: %s', e)
                        self._drop_openrgb()
                        self._set_status('Waiting for OpenRGB…')
                else:
                    self._launch_openrgb(now)
                    self._notify()
            elif self.client.connected and now >= next_drain:
                next_drain = now + 1.0
                self.client.drain()
                if not self.client.connected:
                    log.info('lost the OpenRGB server')
                    self._drop_openrgb()
                    self._set_status('Waiting for OpenRGB…')
                    self._notify()
                elif self.client.list_changed.is_set() or self._rescan.is_set():
                    self._rescan.clear()
                    time.sleep(1.0)   # let OpenRGB finish (re)detection
                    try:
                        self._connect_openrgb()
                    except (OSError, SDKError) as e:
                        log.info('rescan failed: %s', e)
                        self._drop_openrgb()
                    self._notify()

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
                if kind == STREAM_BLACK:
                    w.submit([(0, 0, 0)] * max(1, w.dev.led_count))
                    continue
                (sync_devs if kind == STREAM_SYNC else own).append(w.dev)
            self._render_group(self.cfg.sync, t, sync_devs)
            for d in own:
                self._render_group(self.cfg.device(d.key).software, t, [d])

    def _render_group(self, p: EffectParams, t: float, devs: list[Device]):
        if not devs:
            return
        info = EFFECTS_BY_ID.get(p.effect)
        if info and info.spatial:
            # Same wave length and phase along every zone; no fake cross-device layout.
            for d in devs:
                self.workers[d.key].submit(render_spatial(p, t, d.led_zone_index()))
        else:
            c = render_uniform(p, t)
            for d in devs:
                self.workers[d.key].submit([c] * max(1, d.led_count))
