# Copyright (c) 2026 GUDUUOS INC. SPDX-License-Identifier: AGPL-3.0-only
"""Retain readable license/notice files from the locked frontend build dependencies."""
from pathlib import Path
import re
import sys

root = Path(sys.argv[1])
output = Path(sys.argv[2])
parts = ['Third-party notices from the locked MAS frontend dependency installation.\n']
for path in sorted(root.rglob('*')):
    if path.is_symlink() or not path.is_file():
        continue
    if not re.match(r'^(LICENSE|LICENCE|COPYING|NOTICE|OFL)([.\-_]|$)', path.name, re.I):
        continue
    if path.stat().st_size > 2_000_000:
        raise ValueError('Unexpected license file size: ' + str(path))
    text = path.read_text(errors='replace')
    if '\x00' in text:
        continue
    parts.append('\n===== ' + str(path.relative_to(root)) + ' =====\n' + text)
if len(parts) == 1:
    raise ValueError('No dependency notices found')
output.write_text('\n'.join(parts))
