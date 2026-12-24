# SPDX-FileCopyrightText: 2026 GUDUUOS INC.
# SPDX-License-Identifier: AGPL-3.0-only
import hashlib
import hmac
import io
import json
import sqlite3
import time
import unittest
from contextlib import nullcontext
from types import SimpleNamespace
from unittest.mock import patch
from guduu_personal.goals import proactive_events as events


class Rejected(Exception):
    pass


class EventTests(unittest.TestCase):
    def setUp(self):
        self.db = sqlite3.connect(':memory:')
        self.addCleanup(self.db.close)
        events.install(self.db)
        self.app = SimpleNamespace(Rejected=Rejected,database=lambda:nullcontext(self.db),
                                   account=lambda c,a:{'enabled':True})
        self.db.execute('INSERT INTO personal_event_subscriptions VALUES(?,?,?,?)',
                        (events.owner_key('T123','U123'),'owner','g1',int(time.time())-5))
        self.data = dict(event_time=int(time.time()),type='event_callback',api_app_id='APP',team_id='T123',
                         event=dict(type='star_added',user='U123',item=dict(type='message',
                             channel='C1',message={'ts':'10.123','text':'private'})))
        self.policy = {'enabled':True,'min_interval':300,'paused_until':0}
        for target, value in [('guduu_personal.connectors.slack_connection.config',{'signing_secret':'secret','api_app_id':'APP'}),
                              ('guduu_personal.connectors.slack_connection.binding','g1'),('guduu_personal.goals.goal_notifications.settings',{'enabled':True}),
                              ('guduu_personal.goals.goal_followup.settings',{'saved_message_notices':self.policy})]:
            self.enterContext(patch(target,return_value=value))
        self.enqueue = self.enterContext(patch('guduu_personal.goals.goal_notifications.enqueue'))

    def send(self, *, age=0, corrupt=False):
        stamp=str(int(time.time())-age)
        raw=json.dumps(self.data).encode()
        signature=hmac.new(b'secret',b'v0:'+stamp.encode()+b':'+raw,hashlib.sha256).hexdigest()
        return events.receive(self.app,SimpleNamespace(stream=io.BytesIO(raw),headers={
            'X-Slack-Request-Timestamp':stamp,'X-Slack-Signature':'v0='+('0'*64 if corrupt else signature)}))

    def test_replay_and_frequency(self):
        self.send()
        self.data['event_id']='retry'
        self.send()
        self.data['event']['item']['message']['ts']='11.123'
        self.send()
        self.assertEqual(self.enqueue.call_count,1)
        self.assertNotIn('private',str(self.db.execute('SELECT * FROM personal_event_receipts').fetchall()))

    def test_signature_owner_and_revocation(self):
        for kwargs in ({'age':301},{'corrupt':True}):
            with self.assertRaises(Rejected):self.send(**kwargs)
        with patch('guduu_personal.connectors.slack_connection.binding',return_value='g2'):self.send()
        self.data['team_id']='T999'
        self.send()
        self.enqueue.assert_not_called()

    def test_pause_does_not_replay_suppressed_event(self):
        self.policy['paused_until']=int(time.time())+60
        self.send()
        self.policy['paused_until']=0
        self.send()
        self.enqueue.assert_not_called()
        self.data['event']['item']['message']['ts']='12.1'
        self.send()
        self.enqueue.assert_called_once()

    def test_event_before_consent_is_ignored(self):
        self.data['event_time']-=30
        self.send()
        self.enqueue.assert_not_called()


import test_idea_board
from guduu_personal.goals import goal_followup
from guduu_personal.goals import goal_notifications


class SavedMessagePolicyTests(unittest.TestCase):
    def setUp(self):
        board=test_idea_board.IdeaBoard()
        board.setUp()
        self.addCleanup(board.tearDown)
        self.app,self.c=board.app,board.c
        self.account={'enabled':True,'slack_connection':{'team_id':'T123','user_id':'U123','generation':'g1','scopes':'stars:read'}}
        self.app.account=lambda c,actor:self.account
        goal_followup.install(self.c)
        self.enterContext(patch('guduu_personal.connectors.slack_connection.binding',return_value='g1'))

    def configure(self, revision, **changes):
        settings={**goal_followup.DEFAULT_SETTINGS,**changes}
        return goal_followup.handle_settings(self.app,'owner',dict(action='goal_schedule',revision=revision,settings=settings))['goal_schedule']

    def test_existing_client_edit_preserves_preference(self):
        policy=dict(enabled=True,min_interval=1800,paused_until=0)
        result=self.configure('',saved_message_notices=policy)
        latest=self.configure(result['revision'],hour=10)
        self.assertEqual(latest['saved_message_notices'],policy)
        self.configure(latest['revision'],saved_message_notices={**policy,'enabled':False})
        self.assertEqual(self.c.execute('SELECT COUNT(*) FROM personal_event_subscriptions').fetchone()[0],0)

    def test_missing_grant_does_not_save_policy(self):
        self.account['slack_connection']['scopes']='channels:read'
        with self.assertRaises(self.app.Rejected):
            self.configure('',saved_message_notices=dict(enabled=True,min_interval=60,paused_until=0))
        self.assertFalse(goal_followup.settings(self.app,self.c,'owner')['configured'])

    def test_feedback_requires_own_sent_proactive_notice(self):
        ident='a'*64
        self.c.execute('INSERT INTO personal_goal_outbox(actor,id,state,created,document) VALUES(?,?,?,?,?)',
                       ('owner',ident,'queued',100,self.app.seal('owner','goal-notice:'+ident,{'kind':events.TOPIC})))
        self.c.commit()
        body=dict(action='proactive_notice_feedback',revision='',notice=ident,useful=True)
        with self.assertRaises(self.app.Rejected):events.feedback(self.app,'owner',body)
        self.c.execute("UPDATE personal_goal_outbox SET state='sent'")
        self.c.commit()
        with self.assertRaises(self.app.Rejected):events.feedback(self.app,'another',body)
        events.feedback(self.app,'owner',body)
        events.feedback(self.app,'owner',{**body,'useful':False})
        self.assertEqual(tuple(self.c.execute('SELECT COUNT(*),SUM(useful) FROM personal_event_feedback').fetchone()),(1,0))
