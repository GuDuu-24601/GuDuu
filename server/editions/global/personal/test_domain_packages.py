# SPDX-FileCopyrightText: 2026 GUDUUOS INC.
# SPDX-License-Identifier: AGPL-3.0-only
"""Logical dispatch identifiers resolve to canonical modules without root aliases."""
import importlib
import json
from pathlib import Path
import unittest
from unittest.mock import patch


class DomainPackageTests(unittest.TestCase):
    def test_logical_and_canonical_imports_share_module_and_patches(self):
        root = Path(__file__).resolve().parents[3]
        rows = json.loads((root / 'docs/development/domain-module-map.json').read_text())
        self.assertEqual({row['canonical'].split('.')[1] for row in rows},
                         {'models', 'execution', 'search', 'discovery', 'prompts', 'context', 'catalog', 'accounts', 'goals', 'memory', 'files', 'billing', 'channel', 'connectors', 'privacy', 'office', 'terminal'})
        from guduu_personal import domain_imports
        self.assertEqual(dict(domain_imports.MODULES),
                         {row['legacy']: row['canonical'] for row in rows})
        for row in rows:
            with self.subTest(module=row['legacy']):
                legacy = domain_imports.import_module(row['legacy'])
                self.assertFalse((root / 'editions/global/personal' / (row['legacy'] + '.py')).exists())
                canonical = importlib.import_module(row['canonical'])
                self.assertIs(legacy, canonical)
                self.assertIs(domain_imports.import_module(row['legacy']), canonical)
                self.assertIs(domain_imports.import_module(row['canonical']), canonical)
                sentinel = object()
                with patch.object(legacy, '_compatibility_probe', sentinel, create=True):
                    self.assertIs(canonical._compatibility_probe, sentinel)
                self.assertFalse(hasattr(canonical, '_compatibility_probe'))


if __name__ == '__main__':
    unittest.main()
