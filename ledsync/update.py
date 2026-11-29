# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 Huy Pham
"""Update check against GitHub Releases, and verified download of the .deb asset.

Network access happens only when the user asks for it (menu: "Check for Updates…").
Nothing personal is sent: a plain GET to the public GitHub API with a generic User-Agent.
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import urllib.error
import urllib.request
from dataclasses import dataclass

from . import VERSION
from .i18n import _

GITHUB_REPO = 'huysien/led-sync-linux'
HOMEPAGE = f'https://github.com/{GITHUB_REPO}'
API_LATEST = f'https://api.github.com/repos/{GITHUB_REPO}/releases/latest'
USER_AGENT = f'led-sync/{VERSION} (update check)'
TIMEOUT = 15
DEB_INSTALL_DIR = '/usr/lib/led-sync'
# 1.2.0+ bundle OpenRGB and are amd64; earlier releases were 'all'.
DEB_ASSET = re.compile(r'led-sync_[\w.+~-]+_(amd64|all)\.deb')
ALLOWED_DOWNLOAD_HOSTS = ('https://github.com/', 'https://objects.githubusercontent.com/',
                          'https://release-assets.githubusercontent.com/')


class UpdateError(Exception):
    pass


@dataclass
class Release:
    version: str
    tag: str
    page_url: str
    notes: str
    deb_url: str | None
    deb_name: str | None
    deb_sha256: str | None


def parse_version(text: str | None):
    """'v1.2.3' / '1.2.3' -> (1, 2, 3); None if it is not a plain dotted version."""
    m = re.fullmatch(r'v?(\d+(?:\.\d+)*)', (text or '').strip())
    return tuple(int(x) for x in m.group(1).split('.')) if m else None


def is_newer(candidate: str, current: str = VERSION) -> bool:
    a, b = parse_version(candidate), parse_version(current)
    if a is None or b is None:
        return False
    n = max(len(a), len(b))
    return a + (0,) * (n - len(a)) > b + (0,) * (n - len(b))


def installed_from_deb() -> bool:
    return os.path.realpath(__file__).startswith(DEB_INSTALL_DIR + '/')


def parse_release(data: dict) -> Release:
    tag = data.get('tag_name') or ''
    version = tag[1:] if tag.startswith('v') else tag
    deb_url = deb_name = deb_sha = None
    for asset in data.get('assets') or []:
        name = asset.get('name') or ''
        if DEB_ASSET.fullmatch(name):
            deb_url, deb_name = asset.get('browser_download_url'), name
            digest = asset.get('digest') or ''
            deb_sha = digest[7:].lower() if digest.startswith('sha256:') else None
            break
    return Release(version, tag, data.get('html_url') or HOMEPAGE + '/releases',
                   (data.get('body') or '').strip(), deb_url, deb_name, deb_sha)


def plain_notes(markdown: str, max_lines: int = 8) -> str:
    """Turn GitHub release notes (Markdown) into a few plain-text lines for a dialog."""
    lines = []
    for line in markdown.splitlines():
        line = line.strip()
        if not line or line.startswith('#') or 'Full Changelog' in line:
            continue
        line = re.sub(r'\*\*|__|`', '', line)
        line = re.sub(r'\[([^\]]+)\]\([^)]+\)', r'\1', line)        # [text](url) -> text
        line = re.sub(r' by @[\w-]+ in https?://\S+$', '', line)       # generated-notes suffix
        line = re.sub(r'^[*-]\s+', '• ', line)
        lines.append(line)
    if len(lines) > max_lines:
        lines = lines[:max_lines] + ['…']
    return '\n'.join(lines)


def fetch_latest() -> Release | None:
    """Latest published release, or None if the project has no release yet."""
    req = urllib.request.Request(API_LATEST, headers={
        'Accept': 'application/vnd.github+json', 'User-Agent': USER_AGENT})
    try:
        with urllib.request.urlopen(req, timeout=TIMEOUT) as resp:
            data = json.load(resp)
    except urllib.error.HTTPError as e:
        if e.code == 404:
            return None
        if e.code == 403:
            raise UpdateError(_('GitHub rate limit reached, try again later.')) from e
        raise UpdateError(_('GitHub returned HTTP {code}.').format(code=e.code)) from e
    except (urllib.error.URLError, TimeoutError, OSError) as e:
        raise UpdateError(_('Cannot reach GitHub: {reason}').format(
            reason=getattr(e, 'reason', e))) from e
    except ValueError as e:
        raise UpdateError(_('Unexpected response from GitHub.')) from e
    return parse_release(data)


def download_deb(release: Release, dest_dir: str | None = None) -> str:
    """Download the release's .deb, verify its SHA-256 if GitHub published one. Returns the path."""
    if not release.deb_url:
        raise UpdateError(_('This release has no .deb package attached.'))
    if not release.deb_url.startswith(ALLOWED_DOWNLOAD_HOSTS):
        raise UpdateError(_('Refusing to download from an unexpected address.'))
    dest_dir = dest_dir or os.path.join(
        os.environ.get('XDG_CACHE_HOME') or os.path.expanduser('~/.cache'), 'led-sync')
    os.makedirs(dest_dir, exist_ok=True)
    path = os.path.join(dest_dir, os.path.basename(release.deb_name))
    tmp = path + '.part'
    sha = hashlib.sha256()
    req = urllib.request.Request(release.deb_url, headers={'User-Agent': USER_AGENT})
    try:
        with urllib.request.urlopen(req, timeout=TIMEOUT) as resp, open(tmp, 'wb') as f:
            while chunk := resp.read(65536):
                sha.update(chunk)
                f.write(chunk)
    except (urllib.error.URLError, TimeoutError, OSError) as e:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise UpdateError(_('Download failed: {reason}').format(
            reason=getattr(e, 'reason', e))) from e
    if release.deb_sha256 and sha.hexdigest() != release.deb_sha256:
        os.unlink(tmp)
        raise UpdateError(_('Downloaded file does not match the published checksum.'))
    os.replace(tmp, path)
    os.chmod(path, 0o644)  # apt's sandbox user must be able to read it
    return path


def install_command(deb_path: str) -> list[str]:
    """Command that installs the package with a graphical password prompt (polkit)."""
    return ['pkexec', '/usr/bin/apt-get', 'install', '-y', deb_path]
