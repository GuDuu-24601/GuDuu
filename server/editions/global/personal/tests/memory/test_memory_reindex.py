# SPDX-FileCopyrightText: 2026 GUDUUOS INC.
# SPDX-License-Identifier: AGPL-3.0-only
"""Index worker lifecycle on encrypted account storage, with an isolated index adapter."""
import sys
import unittest
from unittest.mock import patch

from guduu_personal.memory import natural_memory
import test_sessions


class MemoryReindex(unittest.TestCase):
    setUp=test_sessions.Sessions.setUp

    def test_rebuild_retires_old_banks_and_drops_stale_hits_for_only_one_owner(self):
        service=test_sessions.service
        with patch.dict(sys.modules,app=service):
            import memory_worker
        banks={}
        class Index:
            def retain(self,actor,epoch,facts):
                if facts:
                    banks[actor,epoch]=[f['id'] for f in facts]
            def delete(self,actor,epoch):
                banks.pop((actor,epoch),None)
            def recall(self,actor,epoch,text):
                return banks.get((actor,epoch),[])+['foreign-record','stale-record']
        def change(actor,text,forget=False):
            with service.database() as c:
                account=service.account(c,actor)
                state=natural_memory.state(account)
                old=[v['id'] for v in state['facts']]
                entry=dict(key='colour',content=text,evidence=text,replace=old,preference=False,restore=False)
                plan=dict(kind='forget' if forget else 'upsert',facts=[] if forget else [entry],
                          forget=old if forget else [],question='')
                self.assertTrue(natural_memory.apply(state,plan,text,'source')[0])
                service.save(c,actor,account)
                return state['epoch']
        def read(actor):
            with service.database() as c:
                state=natural_memory.state(service.account(c,actor))
                self.assertTrue(state['indexed'])
                return [v['content'] for v in natural_memory.recall(Index(),actor,state,'colour')[0]]
        with patch.object(memory_worker,'service',service),patch.object(memory_worker,'Hindsight',return_value=Index()),patch.object(memory_worker,'enabled',return_value=True):
            first=change('one','violet')
            second=change('two','green')
            memory_worker.once()
            self.assertEqual(read('one'),['violet'])
            changed=change('one','amber')
            memory_worker.once()
            self.assertNotIn(('one',first),banks)
            self.assertEqual(read('one'),['amber'])
            change('one','forget colour',forget=True)
            memory_worker.once()
            self.assertNotIn(('one',changed),banks)
            self.assertEqual(read('one'),[])
            self.assertEqual(read('two'),['green'])
            self.assertIn(('two',second),banks)
