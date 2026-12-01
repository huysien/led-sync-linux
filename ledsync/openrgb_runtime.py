# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 Huy Pham
"""Find, install and start the OpenRGB server.

Lookup order: a command set in the config, the OpenRGB bundled in the .deb
(/usr/lib/led-sync/openrgb), the copy the setup assistant installed
(~/.local/share/led-sync/openrgb), an `openrgb` on PATH (distro package), the Flatpak,
and finally any OpenRGB AppImage in ~/Applications.

The .deb ships OpenRGB unpacked with its udev rules, so packaged installs need nothing
else. For source installs, the setup assistant downloads the same pinned AppImage
(from this project's GitHub release first, Codeberg as a fallback; the SHA-256 is
checked either way) and unpacks it, so libfuse2 is not needed. The only step that needs
root is copying the udev rules OpenRGB generates and loading i2c-dev (setup_root.sh,
through pkexec).
"""
from __future__ import annotations

import glob
import hashlib
import os
import shutil
import subprocess
import urllib.request

from . import VERSION
from .i18n import _

# Pinned OpenRGB (build-deb.sh reads these lines too; keep the simple `NAME = '...'` form).
OPENRGB_VERSION = '1.1'
OPENRGB_TAG = 'release_1.1'
APPIMAGE_NAME = 'OpenRGB_1.1_x86_64_8e16de2.AppImage'
APPIMAGE_URLS = [
    # Mirror attached to this project's releases, so a change upstream can't break setup.
    f'https://github.com/huysien/led-sync-linux/releases/download/v{VERSION}/{APPIMAGE_NAME}',
    f'https://codeberg.org/OpenRGB/OpenRGB/releases/download/{OPENRGB_TAG}/{APPIMAGE_NAME}',
]
APPIMAGE_SHA256 = 'd556c2273b0ef863dbee7ffdb438304b382add5d685c93c60758b42de3b0268d'
APPIMAGE_SIZE = 37528768

DATA_DIR = os.path.join(os.environ.get('XDG_DATA_HOME') or os.path.expanduser('~/.local/share'),
                        'led-sync', 'openrgb')
EXTRACTED_APPRUN = os.path.join(DATA_DIR, 'squashfs-root', 'AppRun')
# Shipped by the .deb next to the ledsync package: /usr/lib/led-sync/openrgb/AppRun
BUNDLED_APPRUN = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                              'openrgb', 'AppRun')
UDEV_RULES = ('/usr/lib/udev/rules.d/60-led-sync-openrgb.rules',
              '/etc/udev/rules.d/60-openrgb.rules', '/usr/lib/udev/rules.d/60-openrgb.rules',
              '/lib/udev/rules.d/60-openrgb.rules')
SETUP_ROOT = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'setup_root.sh')
SERVER_ARGS = ['--server', '--noautoconnect']


class SetupError(Exception):
    pass


def find_openrgb(configured: str = '') -> tuple[list[str], dict, str] | None:
    """(command, extra env, description) for starting OpenRGB, or None if not installed."""
    if configured:
        path = os.path.expanduser(configured)
        if os.path.exists(path):
            env = {'APPIMAGE_EXTRACT_AND_RUN': '1'} if path.lower().endswith('.appimage') else {}
            return [path], env, path
    if os.access(BUNDLED_APPRUN, os.X_OK):
        return [BUNDLED_APPRUN], {}, _('OpenRGB {version} bundled with LED Sync').format(
            version=OPENRGB_VERSION)
    if os.access(EXTRACTED_APPRUN, os.X_OK):
        return [EXTRACTED_APPRUN], {}, _('OpenRGB {version} installed by LED Sync').format(
            version=OPENRGB_VERSION)
    exe = shutil.which('openrgb')
    if exe:
        return [exe], {}, exe
    if shutil.which('flatpak') and subprocess.run(
            ['flatpak', 'info', 'org.openrgb.OpenRGB'], capture_output=True).returncode == 0:
        return ['flatpak', 'run', 'org.openrgb.OpenRGB'], {}, 'Flatpak org.openrgb.OpenRGB'
    for path in sorted(glob.glob(os.path.expanduser('~/Applications/**/*OpenRGB*.AppImage'),
                                 recursive=True)):
        # Extract-and-run avoids needing libfuse2, which recent Ubuntu doesn't ship.
        return [path], {'APPIMAGE_EXTRACT_AND_RUN': '1'}, path
    return None


def start_server(cmd: list[str], env: dict) -> subprocess.Popen:
    env = {**os.environ, **env}
    if not env.get('DISPLAY') and not env.get('WAYLAND_DISPLAY'):
        env.setdefault('QT_QPA_PLATFORM', 'offscreen')   # e.g. `led-sync off` over SSH
    return subprocess.Popen(cmd + SERVER_ARGS, env=env,
                            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                            start_new_session=True)


def udev_rules_installed() -> bool:
    return any(os.path.exists(p) for p in UDEV_RULES)


def i2c_dev_loaded() -> bool:
    # /sys/class/i2c-dev exists whether i2c-dev is a loaded module or built into the
    # kernel (CONFIG_I2C_CHARDEV=y, e.g. Ubuntu 26.04), unlike /sys/module/i2c_dev.
    return os.path.isdir('/sys/class/i2c-dev')


def missing_requirements() -> list[str]:
    """Human-readable list of what keeps OpenRGB from reaching devices."""
    out = []
    if not udev_rules_installed():
        out.append(_('OpenRGB udev rules (device access without root)'))
    if not i2c_dev_loaded():
        out.append(_('the i2c-dev kernel module (RAM, motherboard and GPU over I2C)'))
    return out


def download_appimage(progress=None) -> str:
    """Download the pinned AppImage into DATA_DIR and verify it. Returns its path.
    Tries each mirror in APPIMAGE_URLS; the checksum is the same for all of them."""
    os.makedirs(DATA_DIR, exist_ok=True)
    path = os.path.join(DATA_DIR, APPIMAGE_NAME)
    tmp = path + '.part'
    errors = []
    for url in APPIMAGE_URLS:
        sha = hashlib.sha256()
        done = 0
        req = urllib.request.Request(url, headers={'User-Agent': 'led-sync (OpenRGB setup)'})
        try:
            with urllib.request.urlopen(req, timeout=30) as resp, open(tmp, 'wb') as f:
                while chunk := resp.read(1 << 16):
                    sha.update(chunk)
                    f.write(chunk)
                    done += len(chunk)
                    if progress:
                        progress(done / APPIMAGE_SIZE)
        except OSError as e:
            errors.append(f'{url.split("/")[2]}: {getattr(e, "reason", e)}')
            continue
        if sha.hexdigest() != APPIMAGE_SHA256:
            errors.append(f'{url.split("/")[2]}: checksum mismatch')
            continue
        os.replace(tmp, path)
        os.chmod(path, 0o755)
        return path
    try:
        os.unlink(tmp)
    except OSError:
        pass
    if all('checksum' in e for e in errors):
        raise SetupError(_('The downloaded OpenRGB does not match the expected checksum.'))
    raise SetupError(_('Download failed: {reason}').format(reason='; '.join(errors)))


def extract_appimage(appimage: str) -> str:
    """Extract next to the AppImage (no FUSE needed). Returns the AppRun path."""
    target = os.path.join(DATA_DIR, 'squashfs-root')
    shutil.rmtree(target, ignore_errors=True)
    r = subprocess.run([appimage, '--appimage-extract'], cwd=DATA_DIR,
                       stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, text=True)
    if r.returncode != 0 or not os.access(EXTRACTED_APPRUN, os.X_OK):
        raise SetupError(_('Could not unpack OpenRGB: {error}').format(error=r.stderr.strip()[-200:]))
    os.unlink(appimage)   # the extracted copy is all we need
    return EXTRACTED_APPRUN


def generate_udev_rules(cmd: list[str], env: dict) -> str:
    """Ask OpenRGB itself for its udev rules (no root needed). Returns the file path."""
    os.makedirs(DATA_DIR, exist_ok=True)
    path = os.path.join(DATA_DIR, '60-openrgb.rules')
    subprocess.run(cmd + ['--generate-udev-rules', path], env={**os.environ, **env},
                   stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=60)
    if not os.path.exists(path) or os.path.getsize(path) == 0:
        raise SetupError(_('OpenRGB did not produce udev rules.'))
    return path


def root_setup_command(rules_path: str) -> list[str]:
    """pkexec command that installs the udev rules and loads i2c-dev."""
    return ['pkexec', '/bin/sh', SETUP_ROOT, rules_path]
