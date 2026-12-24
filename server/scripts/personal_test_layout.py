# SPDX-FileCopyrightText: 2026 GUDUUOS INC.
# SPDX-License-Identifier: AGPL-3.0-only
"""Discover flat and domain fixtures without changing their import identities."""


def fixtures(module):
    paths = sorted([*module.glob('test_*.py'), *(module / 'tests').rglob('test_*.py')])
    by_name = {path.stem: path for path in paths}
    if len(by_name) != len(paths):
        raise ValueError('Ambiguous fixture module name')
    return by_name


def fixture_import_paths(module):
    return sorted({path.parent for path in fixtures(module).values()} - {module})
