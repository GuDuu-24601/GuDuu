# SPDX-FileCopyrightText: 2026 GUDUUOS INC.
# SPDX-License-Identifier: AGPL-3.0-only
import json
import unittest
from guduu_personal.context import context_budget
from guduu_personal.goals import goal_followup
from guduu_personal.catalog import native_capabilities
from guduu_personal.catalog import feature_cards
from test_native_capabilities import surface


class GoalContextBudget(unittest.TestCase):
    def test_new_draft_preserves_index_and_current_steps_with_large_old_goals(self):
        old = [dict(id=str(i), revision='r', title='Existing goal '+str(i),
                    status='active', next_step='Review', steps=[{'evidence':'x'*4000}])
               for i in range(20)]
        decision = dict(action='draft', id='', title='P013',
                        steps=[dict(title='Wait', operation=dict(name='goal.wait',
                              arguments=dict(seconds=1800), acceptance='review'))])
        result = goal_followup.prompt(old, decision)
        self.assertIn(json.dumps(decision), result)
        for item in old:
            self.assertIn(item['title'], result)
        context_budget.check([dict(role='system', content='x'*45000+result),
                              dict(role='user', content='Create the goal')])
        self.assertEqual(len(old[0]['steps'][0]['evidence']), 4000)

    def test_existing_goal_preserves_full_details(self):
        old = [dict(id='one', steps=[dict(evidence='original evidence')])]
        self.assertIn('original evidence', goal_followup.prompt(old, dict(action='progress', id='one')))
        self.assertIn('original evidence', goal_followup.prompt(old, None))

    def test_native_operation_contract_occurs_once(self):
        value = surface()
        value['actions'].append('app.feature_update')
        contract = feature_cards.prompt(value)
        self.assertTrue(contract)
        self.assertEqual(native_capabilities.prompt(value).count(contract), 1)
