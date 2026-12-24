# SPDX-FileCopyrightText: 2026 GUDUUOS INC.
# SPDX-License-Identifier: AGPL-3.0-only
"""Authored for owner-delegated validation; not executed during development."""
import copy
import unittest
from guduu_personal.memory import natural_memory as memory
from hindsight_adapter import Unavailable

class ConversationIdentity(unittest.TestCase):
    def account(self):
        a = {'memory_revision': 0}
        memory.state(a)
        return a

    def plan(self, content, evidence, replace=None, identity=True, restore=False):
        return {'kind':'upsert', 'facts':[{'key':'assistant-role','content':content,
            'evidence':evidence,'replace':replace or [],'preference':False,
            'identity':identity,'restore':restore}], 'forget':[], 'question':''}

    def test_identity_is_a_projection_and_forgetting_removes_it(self):
        a=self.account();data=memory.state(a)
        memory.apply(data,self.plan('Long-term research partner','Be my research partner'),
                     'Be my research partner','turn-1')
        item=memory.identity_projection(a,True)['items'][0];epoch=data['epoch']
        memory.apply(data,{'kind':'forget','facts':[],'forget':[item['id']],'question':''},
                     'Forget that role','turn-2')
        self.assertEqual(memory.identity_projection(a,True)['items'],[])
        self.assertNotEqual(data['epoch'],epoch)
        changed,_=memory.apply(data,self.plan('Long-term research partner','Be my research partner'),
                     'Be my research partner','turn-3')
        self.assertFalse(changed)  # Blocked topic requires explicit restore.

    def test_correction_replaces_source_without_copying_other_accounts(self):
        a=self.account();b=self.account();data=memory.state(a)
        memory.apply(data,self.plan('Research partner','Research partner'),'Research partner','one')
        original=data['facts'][0]['id']
        memory.apply(data,self.plan('Writing partner','Writing partner',[original]),'Writing partner','two')
        items=memory.identity_projection(a,True)['items']
        self.assertEqual([v['content'] for v in items],['Writing partner'])
        self.assertEqual(items[0]['turn'],'two')
        self.assertEqual(memory.identity_projection(b,True)['items'],[])
        self.assertEqual(memory.identity_projection(a,False)['items'],[])

    def test_invalid_evidence_cannot_establish_identity(self):
        a=self.account();before=copy.deepcopy(a)
        with self.assertRaises(Unavailable):
            memory.apply(memory.state(a),self.plan('Role','not supplied'),'ordinary question','one')
        self.assertEqual(a,before)

    def test_legacy_facts_and_forms_are_not_reclassified(self):
        a=self.account();plan=self.plan('A personal preference','Keep it concise',identity=False)
        plan['facts'][0].pop('identity')
        memory.apply(memory.state(a),plan,'Keep it concise','one')
        a['avatar_profile']={'profile':{'role':'Old form role'}}
        self.assertEqual(memory.identity_projection(a,True)['items'],[])

if __name__ == '__main__':
    unittest.main()
