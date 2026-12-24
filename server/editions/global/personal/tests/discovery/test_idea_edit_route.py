# SPDX-FileCopyrightText: 2026 GUDUUOS INC.
# SPDX-License-Identifier: AGPL-3.0-only
"""Exercise the send entry point before any model dispatch or persistence."""
import unittest
import test_main_ai_p1 as fixture
from test_file_intent_negation import EDIT

class IdeaEditRoute(unittest.TestCase):
    call = fixture.ChatPlanning.call
    state = fixture.ChatPlanning.state
    setUp = fixture.ChatPlanning.setUp
    send = fixture.ChatPlanning.send
    def test_edit_confirmation_is_not_rendered_as_a_file(self):
        row, planner = self.send(EDIT, fixture.judgment.fallback(), lambda *a: None)
        planner.assert_not_called()
        self.assertEqual(row['status'], 'succeeded')
        self.assertEqual(row['reply'], 'Answer')
        self.assertIsNone(row.get('generated_file'))
        self.assertIsNone(row.get('goal_receipt'))
        self.assertIsNone(row.get('idea_receipt'))
