#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 Huy Pham
"""Check translation catalogs against the strings used in the code.

Reports, per language: strings missing a translation, translations no longer used,
and translations whose {placeholders} differ from the English source.
Exit status 1 if anything is wrong. Usage: tools/check_translations.py
"""
import ast
import glob
import importlib
import os
import string
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from ledsync import i18n  # noqa: E402
from ledsync.devices import TYPE_LABELS  # noqa: E402
from ledsync.effects import EFFECTS  # noqa: E402


def source_strings() -> set[str]:
    keys = set()
    for path in glob.glob(os.path.join(ROOT, 'ledsync', '*.py')):
        tree = ast.parse(open(path).read(), path)
        for node in ast.walk(tree):
            # _('...') calls
            if (isinstance(node, ast.Call) and getattr(node.func, 'id', None) == '_'
                    and node.args and isinstance(node.args[0], ast.Constant)
                    and isinstance(node.args[0].value, str)):
                keys.add(node.args[0].value)
            # self._set_status('...', ...) in the engine (translated when read)
            if (isinstance(node, ast.Call) and getattr(node.func, 'attr', None) == '_set_status'
                    and node.args and isinstance(node.args[0], ast.Constant)):
                keys.add(node.args[0].value)
    # Translated indirectly: _(e.label), _(TYPE_LABELS[...]), the 'auto' language name.
    keys.update(e.label for e in EFFECTS)
    keys.update(TYPE_LABELS.values())
    keys.add(i18n.LANGUAGES['auto'])
    keys.add('Starting')
    return keys


def fields(s: str) -> set[str]:
    return {f for _, f, _, _ in string.Formatter().parse(s) if f}


def main() -> int:
    used = source_strings()
    bad = False
    for code in i18n.LANGUAGES:
        if code in ('auto', 'en'):
            continue
        cat = importlib.import_module(f'ledsync.locales.{code}').TRANSLATIONS
        missing = sorted(used - cat.keys())
        unused = sorted(cat.keys() - used)
        mismatch = sorted(k for k in used & cat.keys() if fields(k) != fields(cat[k]))
        print(f'{code}: {len(used & cat.keys())}/{len(used)} translated')
        for label, items in (('missing', missing), ('unused', unused), ('placeholder mismatch', mismatch)):
            for k in items:
                print(f'  {label}: {k!r}')
        bad |= bool(missing or unused or mismatch)
    return 1 if bad else 0


if __name__ == '__main__':
    sys.exit(main())
