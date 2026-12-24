# SPDX-FileCopyrightText: 2026 GUDUUOS INC.
# SPDX-License-Identifier: AGPL-3.0-only
"""Realistic envelope regressions without models, provider keys or production data."""
import copy
import json
import unittest
from unittest.mock import Mock, patch
from guduu_personal.context import context_budget as budget
from guduu_personal.execution import agent_loop
from guduu_personal.billing import usage_transport


class ContextBudget(unittest.TestCase):
    def test_long_system_survives_verbatim_and_newest_pair_is_retained(self):
        pairs = [[{'role':'user','content':'u'*12000}, {'role':'assistant','content':'a'*12000}] for _ in range(10)]
        original=copy.deepcopy(pairs)
        rows=budget.assemble('rules'*10000,pairs,'current request')
        self.assertEqual(rows[0]['content'],'rules'*10000)
        self.assertEqual(rows[-1]['content'],'current request')
        self.assertEqual(rows[-3:-1],pairs[-1])
        self.assertEqual(pairs,original)
        budget.check(rows)
        self.assertLess(len(rows),22)

    def test_cjk_byte_limit_is_not_confused_with_character_limit(self):
        rows=[{'role':'system','content':'規'*50000},{'role':'user','content':'問'*20000}]
        with self.assertRaises(budget.ContextLimit) as caught:budget.check(rows)
        self.assertEqual(caught.exception.code,'CONTEXT_BYTE_LIMIT')
        self.assertEqual(caught.exception.report['total_chars'],70000)

    def test_mandatory_context_is_never_sliced_or_silently_dropped(self):
        for system,text in [('s'*64001,'x'),('s','x'*32001)]:
            with self.subTest(system=len(system),text=len(text)), self.assertRaises(budget.ContextLimit):
                budget.assemble(system,[],text)

    def test_tool_exchange_and_current_user_are_protected(self):
        trail=[{'role':'assistant','content':'action'*5000},{'role':'user','content':'result'*4000}]
        with self.assertRaises(budget.ContextLimit):budget.assemble('s'*64000,[],'u'*32000,trail)
        rows=budget.assemble('rules',[],'owner',trail)
        self.assertEqual(rows[1:], [{'role':'user','content':'owner'}]+trail)

    def test_oversized_history_pair_is_removed_whole(self):
        history=[{'role':'user','content':'old'}, {'role':'assistant','content':'a'*32001}]
        self.assertEqual(agent_loop.assemble('rules',agent_loop.conversation(history),'now',[]),
                         [{'role':'system','content':'rules'},{'role':'user','content':'now'}])

    def test_terminal_keeps_its_existing_64kb_last_message_contract(self):
        rows=[{'role':'system','content':'s'},{'role':'user','content':'x'*50000}]
        budget.check(rows,decision_format='existing-terminal-contract')
        with self.assertRaises(budget.ContextLimit):budget.check(rows)
        rows[-1]['content']='中'*22000
        with self.assertRaises(budget.ContextLimit):budget.check(rows,decision_format='existing-terminal-contract')

    def test_routing_payload_preserves_current_task_and_drops_old_pairs(self):
        data={'latest':'current'*4000,'existing_proposal':{'id':'original'},'goals':[{'id':'goal'}],
              'history':[{'role':'user','content':'old'*3000},{'role':'assistant','content':'reply'*2000}]}
        result=json.loads(budget.routing_data(data))
        self.assertEqual(result['latest'],data['latest'])
        self.assertEqual(result['goals'],data['goals'])
        self.assertEqual(result['existing_proposal'],data['existing_proposal'])
        self.assertEqual(result['history'],[])
        self.assertEqual(len(data['history']),2)

    def test_preflight_blocks_before_reservation_and_network(self):
        meter,client=Mock(),Mock()
        settings={'model':'fixture','key':'fixture','endpoint':'https://fixture.invalid','_meter':meter}
        with patch.object(usage_transport.task_budget,'checkpoint') as checkpoint:
            with self.assertRaises(budget.ContextLimit):
                usage_transport.post(client,settings,messages=[{'role':'system','content':'x'*64001},{'role':'user','content':'u'}],max_tokens=100)
            checkpoint.assert_not_called()
        meter.post.assert_not_called();client.post.assert_not_called()

    def test_hundred_goals_and_ideas_keep_index_and_expand_selected_goal(self):
        goals=[{'id':f'{i:032x}','revision':'r'*36,'title':'Project '+str(i),'status':'active',
                'steps':[{'title':'Step','criteria':'evidence '*100} for _ in range(10)]} for i in range(100)]
        ideas=[{'id':f'{i+100:032x}','revision':'r'*36,'text':'Idea '+str(i)+' x'*200,'stage':'idea'} for i in range(100)]
        data={'latest':'Continue '+goals[42]['id'],'history':[],'goals':goals,'ideas':ideas}
        messages=budget.planning_messages('Rules remain mandatory.',data)
        budget.check(messages)
        self.assertTrue(messages[0]['content'].startswith('Rules remain mandatory.'))
        for row in goals+ideas:self.assertIn(row['id'],messages[0]['content'])
        loaded=json.loads(messages[1]['content'])
        self.assertEqual(loaded['latest'],data['latest'])
        self.assertIn(goals[42],loaded['goals'])
        value={'intent':'reply','task_type':'general','difficulty':'standard','goal':{'id':goals[99]['id']}}
        self.assertNotIn('goal',budget.guard_planning(value,messages))
        value['goal']['id']=goals[42]['id']
        self.assertEqual(budget.guard_planning(value,messages),value)
