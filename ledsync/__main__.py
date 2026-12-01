# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 Huy Pham
"""Entry point: `python3 -m ledsync [on | off | status] [--hidden | --headless | --list]`."""
from __future__ import annotations

import argparse
import logging
import signal
import sys
import threading


def main(argv=None):
    ap = argparse.ArgumentParser(prog='led-sync', description='LED Sync')
    ap.add_argument('command', nargs='?', choices=('on', 'off', 'status'),
                    help='turn every LED on or off (also works over SSH), or show the state')
    ap.add_argument('--hidden', action='store_true', help='start in the tray without a window')
    ap.add_argument('--headless', action='store_true', help='run the engine without any GUI')
    ap.add_argument('--list', action='store_true', help='list detected devices and exit')
    ap.add_argument('--setup-openrgb', action='store_true',
                    help="disable OpenRGB's own detectors for hardware LED Sync drives natively")
    ap.add_argument('-v', '--verbose', action='store_true')
    args = ap.parse_args(argv)
    quiet = args.command is not None   # CLI output is the result, not the engine's log
    logging.basicConfig(level=logging.DEBUG if args.verbose else
                        logging.WARNING if quiet else logging.INFO,
                        format='%(asctime)s %(levelname)s %(name)s: %(message)s')

    from .config import Config
    from .engine import Engine

    if args.setup_openrgb:
        return setup_openrgb()

    if args.command:
        from .cli import lights_command
        return lights_command(args.command)

    if args.list:
        from .devices import FusionGPUDevice, KeychronDevice, OpenRGBDevice, sort_key
        from .sdk import OpenRGBClient, SDKError
        cfg = Config.load()
        c = OpenRGBClient(cfg.openrgb_host, cfg.openrgb_port)
        try:
            c.connect()
            devs = [OpenRGBDevice(c, x) for x in c.controllers()]
            print(f'OpenRGB server: protocol {c.protocol}')
        except (OSError, SDKError) as e:
            from .openrgb_runtime import find_openrgb
            found = find_openrgb(cfg.openrgb_command)
            print(f'OpenRGB server not reachable ({e}).',
                  f'Installed: {found[2]}' if found else 'OpenRGB is not installed;',
                  '' if found else 'open LED Sync and choose "Set Up…".')
            devs = []
        g = FusionGPUDevice.detect(cfg.gpu_direct_zones)
        if g:
            devs.append(g)
        if not any('Keychron' in d.name for d in devs):
            k = KeychronDevice.detect()
            if k:
                devs.append(k)
        devs.sort(key=sort_key)
        for d in devs:
            fx = ', '.join(e.label for e in d.hardware_effects()[:6])
            print(f'{d.kind:12} {d.name:36} leds={d.led_count:<4} stream={str(d.streamable):5} '
                  f'built-in: {fx}…')
        c.close()
        return 0

    if args.headless:
        cfg = Config.load()
        eng = Engine(cfg)
        done = threading.Event()
        signal.signal(signal.SIGINT, lambda *_: done.set())
        signal.signal(signal.SIGTERM, lambda *_: done.set())
        eng.start()
        while not done.wait(5):
            logging.info('%s | frame %.2f ms | %s', eng.status, eng.frame_ms,
                         ' | '.join(f'{d.name}: {eng.describe(d)}' for d in eng.devices))
        eng.stop()
        return 0

    from .app import run
    return run(hidden=args.hidden)


def setup_openrgb() -> int:
    from .openrgb_setup import OPENRGB_CONFIG, disable_native_detectors
    try:
        names, changed = disable_native_detectors()
    except (OSError, ValueError):
        print(f'{OPENRGB_CONFIG} not found: start OpenRGB once first')
        return 1
    for n in names:
        print(f"OpenRGB detector '{n}': {'disabled' if n in changed else 'already disabled'}")
    if changed:
        print('restart the OpenRGB server for this to take effect')
    elif not names:
        print('no natively-driven hardware on this machine; nothing to change')
    return 0


if __name__ == '__main__':
    sys.exit(main())
