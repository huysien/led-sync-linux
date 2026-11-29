#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 Huy Pham
"""Check translation catalogs against the strings used in the code.

Reports, per language: strings missing a translation, translations no longer used,
and translations whose {placeholders} differ from the English source.
Also reports functions where `_` is a local name (a parameter such as `*_`, or an
assignment such as `x, _ = ...`) while the function calls `_()`: there `_` is no longer
the translation function and the call fails at runtime.
Exit status 1 if anything is wrong. Usage: tools/check_translations.py
"""
import ast
import glob
import importlib
import os
import string
import symtable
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


def shadowed_translation(root: str = ROOT) -> list[str]:
    """Scopes that bind `_` locally and also call it (symtable = the compiler's own view)."""
    problems = []

    def walk(table, path):
        if table.get_type() == 'function':
            try:
                sym = table.lookup('_')
            except KeyError:
                sym = None
            if sym is not None and sym.is_local() and sym.is_referenced():
                problems.append(f'{path}:{table.get_lineno()} {table.get_name()}()')
        for child in table.get_children():
            walk(child, path)

    for path in sorted(glob.glob(os.path.join(root, 'ledsync', '*.py'))):
        src = open(path).read()
        walk(symtable.symtable(src, path, 'exec'), os.path.relpath(path, root))
    return problems


def fields(s: str) -> set[str]:
    return {f for _, f, _, _ in string.Formatter().parse(s) if f}


def main() -> int:
    used = source_strings()
    bad = False
    for p in shadowed_translation():
        print(f'_ shadowed (translation call will fail): {p}')
        bad = True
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
