# SPDX-FileCopyrightText: 2026 GUDUUOS INC.
# SPDX-License-Identifier: AGPL-3.0-only
"""Authenticated ordinary chat, actual executor, synthetic reads only."""
import time
import unittest
import uuid
from unittest.mock import patch

import test_sessions as fixture
from guduu_personal.goals import goal_automation as flow
from guduu_personal.goals import goal_followup
from guduu_personal.goals.goal_operations import OfflineReads

service = fixture.service


class Reads:
    def __init__(self):
        self.epoch = 'one'
        self.calls = []
        self.failure = None

    def binding(self, actor, op):
        return actor + self.epoch + op['name']

    def read(self, actor, op, request, expected):
        self.calls.append((op['name'], request))
        if self.failure:
            return self.failure
        if op['name'] == 'gmail.read':
            return dict(status='ready', items=[dict(subject='離線項目進展'), dict(subject='Verification code 123456')])
        return dict(status='ready', items=[dict(title='週五例會')])


class ChatExecution(unittest.TestCase):
    call = fixture.Sessions.call
    state = fixture.Sessions.state

    def setUp(self):
        fixture.Sessions.setUp(self)
        with service.database() as c:
            for table in ('personal_ideas','personal_goal_grants','personal_goal_runs','personal_goal_outbox'):
                c.execute('DELETE FROM '+table)
        self.reads = Reads()
        self.enterContext(patch.object(service, 'offline_goal_connector', OfflineReads(self.reads.binding, self.reads.read), create=True))
        self.model_call = self.enterContext(patch.object(service, 'generate', side_effect=AssertionError('model')))
        self.addCleanup(self.model_call.assert_not_called)

    def request(self, text, actor='one'):
        a = self.state(actor)
        return dict(action='send', thread=a['thread'], revision=a['revision'], id=uuid.uuid4().hex,
                    text=text, consent=True)

    def send(self, text, actor='one'):
        body = self.request(text, actor)
        response = self.call(body, actor)
        self.assertEqual(response.status_code, 200, response.json)
        return next(r for r in response.json['turns'] if r['id'] == body['id'])

    def plan(self):
        row = self.send('幫我匯總未讀郵件和日程，生成報告')
        self.assertEqual(row['goal_progress']['state'], 'proposed')
        self.ident = row['goal_receipt']
        self.assertIn(self.ident[:8], row['reply'])
        self.assertFalse(self.reads.calls)
        self.tick()
        self.assertFalse(self.reads.calls)

    def tick(self, offset=0):
        flow.tick(service, time.time()+offset, only=('one', self.ident))

    def test_full(self):
        self.plan()
        approval = self.request('確認執行 #'+self.ident[:8])
        self.assertEqual(self.call(approval).status_code, 200)
        self.assertEqual(self.call(approval).status_code, 200)
        self.assertEqual(self.call(self.request('確認執行')).status_code, 409)
        self.tick()
        row = self.send('查看進度')
        self.assertEqual(row['goal_progress']['completed'], 1)
        self.assertEqual(self.send('暫停任務')['goal_progress']['state'], 'paused')
        self.tick()
        self.assertEqual(len(self.reads.calls), 1)
        self.send('繼續執行')
        self.tick()
        self.tick()
        row = self.send('查看成果')
        self.assertEqual(row['goal_progress']['state'], 'delivered', row)
        self.assertEqual(row['goal_progress']['evidence_ids'], [r[1] for r in self.reads.calls])
        self.assertIn('離線項目進展', row['reply'])
        self.assertIn('週五例會', row['reply'])
        self.assertNotIn('123456',row['reply'])
        self.assertEqual(row['goal_receipt'],self.ident)
        self.assertEqual(len(self.reads.calls),2)
        self.reads.epoch = 'revoked'
        self.assertNotIn('離線項目進展',str(self.state()['turns']))

    def test_process_lost_after_dispatch_needs_explicit_retry(self):
        import subprocess
        import sys
        self.plan()
        self.send('確認執行')
        code = """
import os,sys,time,types
sys.modules['runtime']=types.SimpleNamespace(generate=None)
import app
from guduu_personal.goals import goal_automation as flow
app.offline_goal_connector = flow.goal_operations.OfflineReads(
    binding=lambda actor,op:actor+'one'+op['name'],
    read=lambda *args:dict(status='ready',items=[]))
w=flow.claim(app,'one',sys.argv[1],time.time())
assert flow.dispatch(app,w)['status']=='ready'
os._exit(71)
"""
        child = subprocess.run([sys.executable,'-B','-c',code,self.ident],timeout=25)
        self.assertEqual(child.returncode,71)
        self.tick(100)
        self.tick(200)
        self.assertEqual(self.send('查看進度')['goal_progress']['state'],'uncertain')
        self.assertEqual(self.call(self.request('繼續執行')).status_code,409)
        self.assertFalse(self.reads.calls)
        self.send('重試讀取')
        for _ in range(3):
            self.tick()
        self.assertEqual(self.send('查看結果')['goal_progress']['state'],'delivered')
        self.assertEqual(len(self.reads.calls),2)

    def test_network_failure_retry_only_pending_step_and_lost_ack(self):
        self.plan()
        self.send('確認計劃')
        self.tick()
        self.reads.failure = dict(status='unavailable',reason='network')
        self.tick()
        self.tick()
        self.assertEqual(self.send('查看進度')['goal_progress']['state'],'failed')
        self.reads.failure = None
        self.send('重試讀取')
        self.tick()
        self.tick()
        body = self.request('查看結果')
        self.call(body)
        replay = self.call(body)
        self.assertEqual(replay.status_code,200)
        self.assertEqual([r['id'] for r in replay.json['turns']].count(body['id']),1)
        self.assertIn('離線項目進展',str(replay.json['turns']))
        self.assertEqual([r[0] for r in self.reads.calls],['gmail.read','calendar.list','calendar.list'])
        with service.database() as c:
            for r in c.execute("SELECT * FROM turns WHERE actor='one'"):
                self.assertNotIn('離線項目進展',str(service.unseal('one',r['id'],r['document'])))

    def test_plan_edited(self):
        self.plan()
        with service.database() as c:
            _,record=flow.load(service,c,'one',self.ident)
            record['goal']['milestones'][0]['title']='changed'
            goal_followup.save(service,c,'one',record)
        self.assertEqual(self.call(self.request('確認執行')).status_code,409)
        self.tick()
        self.assertFalse(self.reads.calls)

    def test_partial_never_delivered(self):
        self.plan()
        self.send('確認執行')
        self.reads.failure = dict(status='ready',partial=True,items=[dict(subject='partial-label')])
        self.tick()
        self.tick()
        row = self.send('查看結果')
        self.assertEqual(row['goal_progress']['state'],'blocked')
        self.assertNotIn('partial-label',str(row))

    def test_ambiguous_other_account_and_cancel(self):
        self.plan()
        self.send('幫我查看 Slack 和 GitHub')
        self.assertIsNone(self.send('確認執行')['goal_receipt'])
        foreign = self.send('確認執行 #'+self.ident[:8], 'two')
        self.assertIsNone(foreign['goal_receipt'])
        self.tick()
        self.assertFalse(self.reads.calls)
        self.send('確認執行 #'+self.ident[:8])
        self.tick()
        self.send('取消任務 #'+self.ident[:8])
        self.tick()
        self.assertEqual(len(self.reads.calls),1)
        self.assertEqual(self.call(self.request('繼續執行 #'+self.ident[:8])).status_code,409)

    def test_revoked_before_second_dispatch(self):
        self.plan()
        self.send('按計劃執行')
        self.tick()
        self.reads.epoch = 'changed'
        self.tick()
        self.assertEqual(len(self.reads.calls),1)
        self.assertEqual(self.send('查看結果')['goal_progress']['state'],'unavailable')

    def test_source_deleted(self):
        self.plan()
        self.send('確認執行')
        for _ in range(3):
            self.tick()
        state=self.state()
        self.assertIn('離線項目進展',str(state['turns']))
        with service.database() as c:
            c.execute("DELETE FROM turns WHERE actor='one' AND id=?",(state['turns'][0]['id'],))
        self.assertNotIn('離線項目進展',str(self.state()['turns']))

    def test_no_authority_from_ambiguous_text_or_client_mode(self):
        for text in ('好','請幫我查看郵件並發給客戶','匯總未讀郵件和未知來源','不要確認執行','幫我看看'):
            self.assertNotIn('goal_progress',self.send(text))
        self.assertEqual(self.call(dict(self.request('查看郵件'),offline_goal_connector=True)).status_code,400)
        self.assertFalse(self.reads.calls)

    def test_deleted_source_stops_worker(self):
        self.plan()
        self.send('確認執行')
        with service.database() as c:
            _,record=flow.load(service,c,'one',self.ident)
            c.execute("DELETE FROM turns WHERE actor='one' AND id=?",(record['goal']['source_turn'],))
        self.tick()
        self.assertFalse(self.reads.calls)
        self.assertEqual(self.state()['turns'][-1]['goal_progress']['state'],'unavailable')

    def test_no_live_reapproval_after_removing_adapter(self):
        self.plan()
        with service.database() as c:
            row,_=flow.load(service,c,'one',self.ident)
        with patch.object(service,'offline_goal_connector',None):
            body = dict(action='goal_automation',goal=self.ident,revision=row['revision'],
                        enabled=True,max_actions=2,finish='all_verified')
            self.assertEqual(self.call(body).status_code,409)
            self.assertEqual(self.state()['turns'][-1]['goal_progress']['state'],'unavailable')
        self.tick()
        self.assertFalse(self.reads.calls)

    def test_corrupted_latest_evidence_blocks_report(self):
        self.plan()
        self.send('確認執行')
        for _ in range(3):
            self.tick()
        with service.database() as c:
            _,record=flow.load(service,c,'one',self.ident)
            receipts=record['goal']['milestones'][0]['execution_evidence']
            receipts.append(dict(receipts[-1],digest='invalid'))
            goal_followup.save(service,c,'one',record)
        row=self.send('查看成果')
        self.assertEqual(row['goal_progress']['state'],'unavailable')
        self.assertNotIn('離線項目進展',str(row))
