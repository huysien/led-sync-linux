# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 Huy Pham
"""Tiny gettext-style translation layer with no build step.

English source strings stay in the code wrapped in `_()`. A translation is a Python dict
in `ledsync/locales/<code>.py` (`TRANSLATIONS = {english: translated}`); missing entries
fall back to English. Strings with variables use `_('… {name} …').format(name=…)`.
To add a language: add `locales/<code>.py` and an entry in LANGUAGES.
"""
from __future__ import annotations

import importlib
import os

# Language names are shown in their own language; 'System default' is translated.
LANGUAGES = {'auto': 'System default', 'en': 'English', 'vi': 'Tiếng Việt'}

_catalog: dict[str, str] = {}
_current = 'en'


def system_language() -> str:
    for var in ('LANGUAGE', 'LC_ALL', 'LC_MESSAGES', 'LANG'):
        value = os.environ.get(var, '')
        for part in value.split(':'):
            code = part.split('_')[0].split('.')[0].lower()
            if code in LANGUAGES and code != 'auto':
                return code
            if code and code not in ('c', 'posix'):
                return 'en'
    return 'en'


def set_language(code: str) -> str:
    """Activate a language ('auto' = from the environment). Returns the resolved code."""
    global _catalog, _current
    resolved = system_language() if code in (None, '', 'auto') or code not in LANGUAGES else code
    _catalog = {}
    if resolved != 'en':
        try:
            _catalog = importlib.import_module(f'.locales.{resolved}', __package__).TRANSLATIONS
        except (ImportError, AttributeError):
            resolved = 'en'
    _current = resolved
    return resolved


def current() -> str:
    return _current


def _(text: str) -> str:
    return _catalog.get(text, text)
