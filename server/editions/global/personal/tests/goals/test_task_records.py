# SPDX-FileCopyrightText: 2026 GUDUUOS INC.
# SPDX-License-Identifier: AGPL-3.0-only
"""Independent task record cases. Authored only; execution requires owner delegation."""
import copy
import json
import sqlite3
import unittest
from contextlib import contextmanager
from types import SimpleNamespace
from unittest.mock import patch

from guduu_personal.channel import cooperation_channel as tasks


class TaskRecords(unittest.TestCase):
    def setUp(self):
        self.c = sqlite3.connect(':memory:')
        self.c.row_factory = sqlite3.Row
        self.c.execute('CREATE TABLE turns (actor TEXT,id TEXT,thread TEXT,status TEXT,created REAL,document TEXT)')
        tasks.install_records(self.c)
        # Scope-aware codec for persistence tests, not a claim to test production encryption.
        def seal(actor, kind, value):
            return json.dumps({'actor': actor, 'kind': kind, 'value': value})
        def unseal(actor, kind, value):
            raw = json.loads(value)
            if raw['actor'] != actor or raw['kind'] != kind:
                raise ValueError('SCOPE')
            return raw['value']
        @contextmanager
        def database():
            with self.c:
                yield self.c
        self.app = SimpleNamespace(seal=seal, unseal=unseal, database=database)
        self.plan = {'kind':'task_channel', 'task_id':'a'*32, 'version':1,
                     'fields':dict(goal='研究',channel='研究任務',participants='主 AI',tasks='比較來源',resources='公開資料',approval='只讀',limits='未接入',deliverables='比較結果'),
                     'channel_creation':{'request':'b'*32,'name':'研究任務','state':'created','room_id':'!room:test','updated':1}}

    def tearDown(self):
        self.c.close()

    def add_source(self, actor='owner', plan=None):
        doc = {'text':'private conversation must not be copied','reply':'private reply',
               'credentials':'private secret', 'cooperation':plan or self.plan}
        self.c.execute('INSERT INTO turns VALUES (?,?,?,?,?,?)',
                       (actor,'c'*32,'d'*32,'succeeded',1,self.app.seal(actor,'c'*32,doc)))

    def record(self, actor='owner'):
        row = self.c.execute('SELECT document FROM personal_task_records WHERE actor=? AND id=?',(actor,'a'*32)).fetchone()
        return self.app.unseal(actor,'task:'+'a'*32,row['document']) if row else None

    def test_migration_survives_source_deletion_without_copying_chat(self):
        self.add_source()
        tasks.migrate_records(self.app,self.c,'owner')
        self.c.execute('DELETE FROM turns WHERE actor=?',('owner',))
        tasks.migrate_records(self.app,self.c,'owner')
        record = self.record()
        self.assertEqual(record['source'],{'turn':'c'*32,'thread':'d'*32,'version':1})
        self.assertEqual(record['fields'],self.plan['fields'])
        self.assertNotIn('private',json.dumps(record))
        self.assertEqual(self.c.execute('SELECT count(*) FROM turns').fetchone()[0],0)
        self.assertEqual(self.c.execute('SELECT count(*) FROM personal_task_records').fetchone()[0],1)

    def test_actor_scope_and_idempotent_registration(self):
        self.add_source('owner');self.add_source('other')
        tasks.migrate_records(self.app,self.c,'owner')
        self.assertIsNone(self.record('other'))
        tasks.record_task(self.app,self.c,'owner','c'*32,'d'*32,1,self.plan)
        self.assertEqual(self.record()['version'],1)
        tasks.migrate_records(self.app,self.c,'other')
        self.assertEqual(self.c.execute('SELECT count(*) FROM personal_task_records').fetchone()[0],2)
        self.assertEqual(self.record('other')['fields'],self.plan['fields'])

    def test_created_receipt_never_regresses_and_source_cannot_be_rebound(self):
        tasks.record_task(self.app,self.c,'owner','c'*32,'d'*32,1,self.plan)
        pending = copy.deepcopy(self.plan);pending['channel_creation']['state']='pending'
        tasks.record_task(self.app,self.c,'owner','c'*32,'d'*32,1,pending)
        self.assertEqual(self.record()['channel']['state'],'created')
        with self.assertRaises(ValueError):
            tasks.record_task(self.app,self.c,'owner','e'*32,'d'*32,1,self.plan)
        self.assertEqual(self.record()['source']['turn'],'c'*32)

    def test_current_description_versions_and_stale_observation_does_not_win(self):
        tasks.record_task(self.app,self.c,'owner','c'*32,'d'*32,1,self.plan)
        task={'task_id':'a'*32,'fields':dict(self.plan['fields'],goal='新說明')}
        tasks.observe_task(self.app,'owner','a'*32,task,'新名稱','$new',1)
        self.assertEqual(self.record()['version'],2)
        stale={'task_id':'a'*32,'fields':self.plan['fields']}
        tasks.observe_task(self.app,'owner','a'*32,stale,'舊名稱','$old',1)
        self.assertEqual(self.record()['observed']['fields']['goal'],'新說明')
        tasks.observe_task(self.app,'owner','a'*32,task,'新名稱','$new',2)
        self.assertEqual(self.record()['version'],2)

    def test_failed_migration_does_not_claim_completion(self):
        bad=copy.deepcopy(self.plan);bad['task_id']='invalid'
        self.add_source(plan=bad)
        self.c.commit()
        with self.assertRaises(ValueError),self.c:
            tasks.migrate_records(self.app,self.c,'owner')
        self.assertIsNone(self.c.execute('SELECT 1 FROM personal_task_migrations WHERE actor=?',('owner',)).fetchone())

    def test_unavailable_channel_never_returns_saved_description(self):
        self.add_source()
        tasks.migrate_records(self.app,self.c,'owner')
        self.c.execute('DELETE FROM turns')
        class HTTP:
            def __enter__(self):return self
            def __exit__(self,*args):pass
            def get(self,*args):return SimpleNamespace(status_code=200,json=lambda:{'user_id':'@owner:test'})
        self.app.request=SimpleNamespace(headers={'Authorization':'Bearer owner'})
        self.app.MATRIX='https://unused.invalid'
        self.app.identify=lambda:'owner'
        self.app.snapshot=lambda c,actor:{}
        with patch.object(tasks.httpx,'Client',return_value=HTTP()), \
             patch.object(tasks.channel_identity,'actor_for',return_value='owner'), \
             patch.object(tasks.channel_identity,'credential',return_value={'user_id':'@ai:test'}), \
             patch.object(tasks.channel_identity,'guard',side_effect=tasks.channel_identity.IdentityUnavailable('DENIED')):
            result=tasks.overview(self.app,'owner',{'action':'task_overview','revision':'r','cursor':None})
        item=result['task_overview']['items'][0]
        self.assertEqual(item['status'],'unavailable')
        self.assertEqual(item['name'],'')
        self.assertEqual(item['goal'],'')
        self.assertIsNone(item['room_id'])
        self.assertIsNotNone(self.record())

    def test_uncreated_draft_does_not_become_task(self):
        draft=copy.deepcopy(self.plan);draft.pop('channel_creation')
        tasks.record_task(self.app,self.c,'owner','c'*32,'d'*32,1,draft)
        self.assertIsNone(self.record())


if __name__=='__main__':unittest.main()
