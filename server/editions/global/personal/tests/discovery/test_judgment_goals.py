# SPDX-FileCopyrightText: 2026 GUDUUOS INC.
# SPDX-License-Identifier: AGPL-3.0-only
"""Goal advice validation stays strict both inside and outside the node."""
import importlib
import unittest

import judgment_schema

BASE = {'intent': 'reply', 'task_type': 'general', 'difficulty': 'standard'}


class JudgmentGoalHookTests(unittest.TestCase):
    def setUp(self):
        self.saved = judgment_schema._goal_validator
        self.addCleanup(setattr, judgment_schema, '_goal_validator', self.saved)

    def test_without_node_validator_goal_advice_fails_closed(self):
        judgment_schema._goal_validator = None
        self.assertTrue(judgment_schema.valid(BASE))
        self.assertTrue(judgment_schema.valid({**BASE, 'goal': None, 'idea': None}))
        for key in ('goal', 'idea', 'idea_stage', 'goal_execution'):
            self.assertFalse(judgment_schema.valid({**BASE, key: {'anything': 1}}), key)

    def test_node_registration_uses_node_validators(self):
        judgment_schema._goal_validator = None
        from guduu_personal.discovery import judgment_goals
        importlib.reload(judgment_goals)
        self.assertIs(judgment_schema._goal_validator, judgment_goals.goal_advice_valid)
        self.assertTrue(judgment_schema.valid(BASE))
        self.assertFalse(judgment_schema.valid({**BASE, 'goal': {'bogus': True}}))

    def test_conversation_judgment_registers_validators(self):
        from guduu_personal.context import conversation_judgment  # noqa: F401
        self.assertIsNotNone(judgment_schema._goal_validator)

    def test_register_rejects_non_callable(self):
        with self.assertRaises(TypeError):
            judgment_schema.register_goal_validator(None)


if __name__ == '__main__':
    unittest.main()
