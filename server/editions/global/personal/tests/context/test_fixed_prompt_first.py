# SPDX-FileCopyrightText: 2026 GUDUUOS INC.
# SPDX-License-Identifier: AGPL-3.0-only
"""Fixed instructions lead the prompt so providers can reuse them between questions."""
import os
import unittest

from guduu_personal.catalog import capability_catalog, launch_policy, native_capabilities
from guduu_personal.context import context_budget
from test_native_capabilities import surface

LEAD = 'Current turn: write the answer in English. '


class FixedPromptFirst(unittest.TestCase):
    def setUp(self):
        for var in (context_budget._fixed, context_budget._fallbacks, context_budget._texts):
            token = var.set(None)
            self.addCleanup(var.reset, token)

    def question(self, context, memory, selected=()):
        device = dict(surface(), version=3, context=context)
        catalog = capability_catalog.project({'enabled': True}, device)
        system = (LEAD + 'Current memories JSON: ' + memory + native_capabilities.prompt(device)
                  + capability_catalog.prompt(catalog, compact=True, selected=selected) + ' TOOLS: list')
        context_budget.fixed(capability_catalog.feature_guide())
        return system, context_budget.fixed_first(system, LEAD)

    def test_two_questions_share_the_instructions_and_lose_nothing(self):
        for profile in ('development', 'personal-v1'):
            with self.subTest(profile=profile), launch_policy.using(profile):
                before, first = self.question('a' * 36, 'likes tea')
                _, second = self.question('b' * 36, 'plays chess', {'goals'})
                shared = os.path.commonprefix([first, second])
                self.assertGreater(len(shared), 8000)
                self.assertTrue(shared.startswith(LEAD))
                self.assertIn(context_budget.CONTEXT_HEADING, shared)
                fixed, current = first.split(context_budget.CONTEXT_HEADING, 1)
                for private in ('likes tea', 'a' * 36, 'TOOLS: list'):
                    self.assertNotIn(private, fixed)
                    self.assertIn(private, current)
                self.assertEqual(sorted(first.replace(context_budget.CONTEXT_HEADING, '', 1)), sorted(before))
                self.assertIn('Native report: {', current)

    def test_live_mac_operation_state_is_never_marked_fixed(self):
        device = dict(surface(), version=3, mac_operations={'state': 'running-now'},
                      actions=['app.connector_write', 'app.mac_command'])
        with launch_policy.using('development'):
            text = native_capabilities.prompt(device)
        self.assertIn('running-now', text)
        self.assertFalse(any('running-now' in v for v in context_budget._turn_map(context_budget._fixed)))

    def test_unmarked_or_full_prompt_is_unchanged(self):
        self.assertEqual(context_budget.fixed_first('plain', LEAD), 'plain')
        context_budget.fixed('rules')
        full = 'x' * (context_budget.SYSTEM - 5) + 'rules'
        self.assertEqual(context_budget.fixed_first(full), full)

    def test_oversized_prompt_is_reduced_before_it_is_rearranged(self):
        context_budget.fixed('FIXED')
        native = context_budget.component('native', context_budget.fallback('FIXED' + 'N' * 30000, 'FIXEDn'))
        system = LEAD + 'm' * 40000 + native
        result = context_budget.fixed_first(system, LEAD)
        self.assertEqual(result, LEAD + 'FIXED' + context_budget.CONTEXT_HEADING + 'm' * 40000 + 'n')


if __name__ == '__main__':
    unittest.main()
