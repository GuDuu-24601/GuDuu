# SPDX-FileCopyrightText: 2026 GUDUUOS INC.
# SPDX-License-Identifier: AGPL-3.0-only
"""Authored cases; execution is reserved for explicit owner delegation."""
import json
import sqlite3
import unittest
from contextlib import contextmanager
from types import SimpleNamespace
import sys
import time
from unittest.mock import patch
from guduu_personal.goals import task_lifecycle as lifecycle
from guduu_personal.memory import task_memory as memory
from guduu_personal.channel import channel_autonomy as autonomy


class Lifecycle(unittest.TestCase):
    def setUp(self):
        self.c=sqlite3.connect(':memory:');self.c.row_factory=sqlite3.Row
        lifecycle.install(self.c);memory.install(self.c)
        def seal(actor,kind,doc):return json.dumps([actor,kind,doc])
        def unseal(actor,kind,raw):
            a,k,d=json.loads(raw)
            if (a,k)!=(actor,kind):raise ValueError('scope')
            return d
        @contextmanager
        def database():
            with self.c:yield self.c
        self.app=SimpleNamespace(database=database,seal=seal,unseal=unseal)

    def tearDown(self):self.c.close()

    def test_exact_commands_only(self):
        for text,target in [('停止本次執行','stop'),('[@AI](https://matrix.to/#/%40bot%3Atest) 停止本次執行','stop'),('結束這個任務','ended'),('歸檔這個任務。','archived'),('請恢復本任務','active')]:
            self.assertEqual(lifecycle.command(text,[],'@bot:test'),target)
        for text in ['如果結束這個任務','有人說“歸檔這個任務”','結束其他任務','不要結束這個任務']:
            self.assertIsNone(lifecycle.command(text,[],'@bot:test'))

    def test_stop_epoch_is_durable_and_deduplicated(self):
        lifecycle.apply(self.app,self.c,'a','task','$stop','stop')
        self.assertEqual(lifecycle.current(self.c,'a','task')['state'],'active')
        control=lifecycle.execution_control(self.c,'a','task')
        self.assertEqual(control['revision'],1)
        lifecycle.apply(self.app,self.c,'a','task','$stop','stop')
        self.assertEqual(lifecycle.execution_control(self.c,'a','task'),control)
        lifecycle.apply(self.app,self.c,'a','task','$end','ended')
        control=lifecycle.execution_control(self.c,'a','task')
        lifecycle.apply(self.app,self.c,'a','task','$restore','active')
        self.assertEqual(lifecycle.execution_control(self.c,'a','task'),control)

    def test_archive_requires_ended_task(self):
        with self.assertRaisesRegex(ValueError,'END_TASK_BEFORE_ARCHIVE'):
            lifecycle.apply(self.app,self.c,'a','task','$archive','archived')
        self.assertEqual(lifecycle.current(self.c,'a','task')['state'],'active')
        self.assertEqual(lifecycle.execution_control(self.c,'a','task')['revision'],0)

    def test_nonowner_cannot_control(self):
        incoming={'type':'m.room.message','sender':'other','content':{'msgtype':'m.text','body':'結束這個任務'}}
        with patch.dict(sys.modules, {'channel_dialogue': SimpleNamespace(request_id=lambda *a: 'unused')}), patch.object(memory,'context',side_effect=AssertionError('must not read task')):
            self.assertFalse(lifecycle.handle(self.app,None,'a','owner','robot','room',incoming))

    def test_end_is_idempotent_and_not_success(self):
        first=lifecycle.apply(self.app,self.c,'a','task','$one','ended')
        self.assertEqual(first['state'],'ended')
        state=memory.current(self.c,self.app,'a','task')
        self.assertFalse(state['enabled'])
        self.assertEqual(state['status'],'ended')
        self.assertIsNone(lifecycle.apply(self.app,self.c,'a','task','$one','active'))
        self.assertEqual(lifecycle.current(self.c,'a','task'),first)
        self.assertEqual(memory.current(self.c,self.app,'a','task'),state)
        self.assertEqual(lifecycle.current(self.c,'b','task')['state'],'active')
        self.assertEqual(lifecycle.current(self.c,'a','other')['state'],'active')

    def test_restore_skips_backlog_and_repeated_restore_preserves_manual_pause(self):
        self.c.execute('INSERT INTO personal_task_memory_events(actor,task,scope,event,document,created) VALUES (?,?,?,?,?,?)',('a','task','old','$message','metadata',1))
        lifecycle.apply(self.app,self.c,'a','task','$end','ended')
        with patch.object(lifecycle.time,'time',return_value=123):
            restored=lifecycle.apply(self.app,self.c,'a','task','$restore','active')
        state=memory.current(self.c,self.app,'a','task')
        self.assertEqual(state['cursor'],1)
        self.assertFalse(state['enabled']);self.assertIsNone(state['summary'])
        self.assertEqual(restored['auto_after'],123)
        state['enabled']=False;memory.save(self.c,self.app,'a','task',state)
        lifecycle.apply(self.app,self.c,'a','task','$again','active')
        self.assertFalse(memory.current(self.c,self.app,'a','task')['enabled'])
        self.assertEqual(lifecycle.current(self.c,'a','task'),restored)

    def test_archive_retains_summary_version_and_sources(self):
        state=memory.current(self.c,self.app,'a','task')
        state.update(revision=4,scope='members',summary={'revision':4,'items':[]})
        memory.save(self.c,self.app,'a','task',state)
        lifecycle.apply(self.app,self.c,'a','task','$end','ended')
        lifecycle.apply(self.app,self.c,'a','task','$archive','archived')
        row=self.c.execute('SELECT document FROM personal_task_memory_versions WHERE actor=? AND task=? AND revision=4',('a','task')).fetchone()
        self.assertEqual(self.app.unseal('a','task-memory-version:task:4',row['document'])['revision'],4)
        self.assertEqual(lifecycle.current(self.c,'a','task')['state'],'archived')

    def test_restoring_does_not_reuse_old_enable(self):
        with patch.object(autonomy,'policy',return_value={'scope':'x','since':1000}), patch('guduu_personal.channel.cooperation.room_task',return_value={'task_id':'task'}):
            self.assertIsNotNone(autonomy.authorized(self.app,'a',[],'owner','robot'))
            lifecycle.apply(self.app,self.c,'a','task','$end','ended')
            self.assertIsNone(autonomy.authorized(self.app,'a',[],'owner','robot'))
            with patch.object(lifecycle.time,'time',return_value=2):
                lifecycle.apply(self.app,self.c,'a','task','$restore','active')
            self.assertIsNone(autonomy.authorized(self.app,'a',[],'owner','robot'))
        with patch.object(autonomy,'policy',return_value={'scope':'new','since':3000}), patch('guduu_personal.channel.cooperation.room_task',return_value={'task_id':'task'}):
            self.assertEqual(autonomy.authorized(self.app,'a',[],'owner','robot')['lifecycle_revision'],2)


if __name__=='__main__':unittest.main()

class ForegroundStatus(unittest.TestCase):
    setUp = Lifecycle.setUp
    tearDown = Lifecycle.tearDown
    def test_status_reports_only_authenticated_actors_pending_turns(self):
        self.c.execute('CREATE TABLE turns(actor TEXT,status TEXT,created REAL)')
        self.c.execute("INSERT INTO turns VALUES ('other','pending',?)",(time.time(),))
        self.app.MATRIX='https://fixture';self.app.request=SimpleNamespace(headers={})
        self.app.identify=lambda:'owner'
        response=SimpleNamespace(raise_for_status=lambda:None,json=lambda:{'user_id':'@owner:test'})
        http=SimpleNamespace(get=lambda *a,**kw:response)
        @contextmanager
        def client(*a,**kw):yield http
        events=[{'type':'m.room.create','state_key':'','sender':'@owner:test','content':{'co.guduu.kind':'personal'}}]
        with patch('guduu_personal.privacy.privacy_http.Client',client), patch('guduu_personal.channel.channel_identity.actor_for',return_value='owner'), patch('guduu_personal.channel.channel_identity.guard',return_value=events), patch('guduu_personal.channel.cooperation.room_task',return_value=None):
            body={'action':'task_lifecycle_status','revision':'','room':'!room:test'}
            self.assertFalse(lifecycle.status_api(self.app,'owner',body)['foreground_busy'])
            self.c.execute("INSERT INTO turns VALUES ('owner','pending',?)",(time.time()-600,))
            self.assertFalse(lifecycle.status_api(self.app,'owner',body)['foreground_busy'])
            self.c.execute("UPDATE turns SET created=? WHERE actor='owner'",(time.time(),))
            self.assertTrue(lifecycle.status_api(self.app,'owner',body)['foreground_busy'])
            self.c.execute("UPDATE turns SET status='succeeded' WHERE actor='owner'")
            self.assertFalse(lifecycle.status_api(self.app,'owner',body)['foreground_busy'])
