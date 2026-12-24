# SPDX-FileCopyrightText: 2026 GUDUUOS INC.
# SPDX-License-Identifier: AGPL-3.0-only
"""Task memory cases authored for owner-delegated execution; no live services."""
import json
import sqlite3
import unittest
from contextlib import contextmanager
from types import SimpleNamespace
from unittest.mock import patch

from guduu_personal.memory import task_memory as memory


class TaskMemory(unittest.TestCase):
    def setUp(self):
        self.c=sqlite3.connect(':memory:');self.c.row_factory=sqlite3.Row
        memory.install(self.c)
        def seal(actor,kind,doc):return json.dumps([actor,kind,doc])
        def unseal(actor,kind,raw):
            a,k,d=json.loads(raw)
            if (a,k)!=(actor,kind):raise ValueError('scope')
            return d
        @contextmanager
        def database():
            with self.c:yield self.c
        self.app=SimpleNamespace(seal=seal,unseal=unseal,database=database,OPTIONAL_DISPATCH=frozenset(['task_memory']), WEEKLY_USAGE=True,account=lambda c,a:{'enabled':True})
        self.sources=[{'event':'$one','sender':'@owner:test','text':'發佈日期改到週五','timestamp':1,'digest':'hash'}]
        self.item={'kind':'correction','text':'負責人將發佈日期改到週五','sources':[{'event':'$one','quote':'改到週五'}]}

    def tearDown(self):self.c.close()

    def test_exact_evidence_is_required(self):
        result=memory.validate(json.dumps({'items':[self.item]},ensure_ascii=False),self.sources)
        self.assertEqual(result['items'][0]['kind'],'correction')
        self.item['sources'][0]['quote']='改到週六'
        with self.assertRaises(ValueError):memory.validate(json.dumps({'items':[self.item]}),self.sources)

    def test_foreign_source_and_unverified_completed_category_rejected(self):
        self.item['sources'][0]['event']='$another-channel'
        with self.assertRaises(ValueError):memory.validate(json.dumps({'items':[self.item]}),self.sources)
        self.item['sources'][0]['event']='$one';self.item['kind']='completed'
        with self.assertRaises(ValueError):memory.validate(json.dumps({'items':[self.item]}),self.sources)

    def test_summary_cannot_invent_credentials(self):
        self.item['text']='password: example'
        with self.assertRaises(ValueError):memory.validate(json.dumps({'items':[self.item]}),self.sources)

    def test_only_owner_direct_command_can_pause(self):
        self.assertEqual(memory.command('暫停這個任務的記憶整理','@owner:test','@owner:test',[],'@ai:test'),'pause')
        self.assertIsNone(memory.command('暫停這個任務的記憶整理','@owner:test','@other:test',[],'@ai:test'))
        self.assertIsNone(memory.command('有人說“暫停這個任務的記憶整理”','@owner:test','@owner:test',[],'@ai:test'))
        self.assertEqual(memory.command('恢復這個任務的記憶整理','@owner:test','@owner:test',[],'@ai:test'),'resume')

    def test_state_does_not_cross_actor_or_task(self):
        state=memory.current(self.c,self.app,'a','task');state['enabled']=False
        memory.save(self.c,self.app,'a','task',state)
        self.assertTrue(memory.current(self.c,self.app,'b','task')['enabled'])
        self.assertTrue(memory.current(self.c,self.app,'a','other')['enabled'])

    def test_no_new_content_does_not_call_model(self):
        state=memory.current(self.c,self.app,'a','task');state['scope']='scope'
        memory.save(self.c,self.app,'a','task',state)
        ctx={'task':{'task_id':'task'},'scope':'scope','members':set()}
        with patch.object(memory,'context',return_value=ctx):
            memory.upkeep(self.app,None,'a','owner','robot','room',lambda *_:self.fail('model called'))
        self.assertEqual(self.c.execute('SELECT count(*) FROM personal_task_memory_attempts').fetchone()[0],0)

    def test_failed_batch_is_not_automatically_recharged(self):
        state=memory.current(self.c,self.app,'a','task');state.update(scope='scope',updated=1)
        memory.save(self.c,self.app,'a','task',state)
        self.c.execute('INSERT INTO personal_task_memory_events(actor,task,scope,event,document,created) VALUES (?,?,?,?,?,?)',('a','task','scope','$one','unused',1))
        ctx={'task':{'task_id':'task'},'scope':'scope','members':set()}
        with patch.object(memory,'context',return_value=ctx),patch.object(memory,'materialize',side_effect=ValueError('source disappeared')):
            memory.upkeep(self.app,None,'a','owner','robot','room',lambda *_:self.fail('model called'))
            memory.upkeep(self.app,None,'a','owner','robot','room',lambda *_:self.fail('model retried'))
        self.assertEqual(self.c.execute('SELECT count(*) FROM personal_task_memory_attempts').fetchone()[0],1)
        self.assertEqual(memory.current(self.c,self.app,'a','task')['status'],'unavailable')

    def test_daily_attempt_limit_stops_new_work(self):
        import time
        state=memory.current(self.c,self.app,'a','task');state.update(scope='scope',updated=1)
        memory.save(self.c,self.app,'a','task',state)
        self.c.execute('INSERT INTO personal_task_memory_events(actor,task,scope,event,document,created) VALUES (?,?,?,?,?,?)',('a','task','scope','$one','unused',1))
        for n in range(memory.DAILY_CALLS):
            self.c.execute('INSERT INTO personal_task_memory_attempts VALUES (?,?,?,?,?)',('a','task',str(n),time.time(),'unavailable'))
        with patch.object(memory,'context',return_value={'task':{'task_id':'task'},'scope':'scope','members':set()}):
            memory.upkeep(self.app,None,'a','owner','robot','room',lambda *_:self.fail('budget exceeded'))
        self.assertEqual(memory.current(self.c,self.app,'a','task')['cursor'],0)

    def test_paused_summary_is_not_used(self):
        state=memory.current(self.c,self.app,'a','task');state.update(scope='scope',enabled=False,summary={'items':[self.item],'source_ids':['$one']})
        memory.save(self.c,self.app,'a','task',state)
        with patch.object(memory,'context',return_value={'task':{'task_id':'task'},'scope':'scope','members':set()}):
            self.assertEqual(memory.recall(self.app,None,'a','owner','robot','room'),{'status':'paused','items':[]})

    def test_membership_epoch_change_drops_summary(self):
        state=memory.current(self.c,self.app,'a','task');state.update(scope='old-members',summary={'items':[self.item],'source_ids':['$one']})
        memory.save(self.c,self.app,'a','task',state)
        with patch.object(memory,'context',return_value={'task':{'task_id':'task'},'scope':'new-members','members':set()}):
            self.assertEqual(memory.recall(self.app,None,'a','owner','robot','room')['status'],'not_current')

    def test_deleted_evidence_is_not_replaced_with_cached_summary(self):
        state=memory.current(self.c,self.app,'a','task');state.update(scope='scope',summary={'items':[self.item],'source_ids':['$one']})
        memory.save(self.c,self.app,'a','task',state)
        with patch.object(memory,'context',return_value={'task':{'task_id':'task'},'scope':'scope','members':set()}),patch.object(memory,'materialize',side_effect=ValueError('deleted')):
            self.assertEqual(memory.recall(self.app,None,'a','owner','robot','room')['items'],[])


if __name__=='__main__':unittest.main()
