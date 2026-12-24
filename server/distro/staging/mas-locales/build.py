# Copyright (c) 2026 GUDUUOS INC. SPDX-License-Identifier: AGPL-3.0-only
"""Restrict MAS to GuDuu locales, preserving English fallback for untranslated strings."""
import json
from pathlib import Path
from copy import deepcopy

def merge(target, values):
    for key, value in values.items():
        if isinstance(value, dict):
            merge(target.setdefault(key, {}), value)
        else:
            target[key] = value

base = json.loads(Path('/en.json').read_text())
out = Path('/out')
out.mkdir()
(out/'en.json').write_text(json.dumps(base, ensure_ascii=False))
for locale, overrides in json.loads(Path('/build/overrides.json').read_text()).items():
    value = deepcopy(base)
    merge(value, overrides)
    (out/f'{locale}.json').write_text(json.dumps(value, ensure_ascii=False))

# ICU negotiates browser Chinese tags through script aliases. All aliases use
# the Taiwan catalog; they do not expose additional selectable UI languages.
for alias in ('zh', 'zh-Hant', 'zh-Hans'):
    (out/f'{alias}.json').write_bytes((out/'zh-TW.json').read_bytes())
