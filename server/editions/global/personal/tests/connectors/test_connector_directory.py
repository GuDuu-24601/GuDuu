# SPDX-FileCopyrightText: 2026 GUDUUOS INC.
# SPDX-License-Identifier: AGPL-3.0-only
"""Isolated main-chat connector lifecycle and authority boundaries."""
import hashlib
import json
import os
import unittest
from types import SimpleNamespace
from unittest.mock import patch
import test_sessions as fixture
from test_google_connection import CFG
from guduu_personal.connectors import connector_directory as directory, google_connection as google
from guduu_personal.catalog import launch_policy
from guduu_personal.privacy import privacy_boundary as boundary, privacy_pairing
from guduu_personal.execution.tool_protocol import registry

app = fixture.service
GRANTED = ['openid', 'email', 'profile', google.GMAIL_SCOPE]


class ConnectorChat(unittest.TestCase):
    call = fixture.Sessions.call

    def setUp(self):
        fixture.Sessions.setUp(self)
        self.enterContext(patch.object(google, 'config', return_value=CFG))
        state = self.call().json
        self.body = dict(action='send', revision=state['revision'], thread=state['thread'],
                         id='d'*32, text='你看下我的郵箱有什麼郵件', consent=True)
        self.choice = self.enterContext(patch.object(app.conversation_judgment, 'choose',
            return_value=dict(intent='reply', task_type='general', difficulty='standard',
                              connection='gmail', read_services=['gmail'])))
        with app.database() as c:
            c.execute('DELETE FROM personal_ideas')
            account = app.account(c,'one')
            account['google_connection'] = dict(client=CFG['client_id'],generation='original',scopes=[google.GMAIL_SCOPE],
                refresh_token='fixture-refresh',access_token='fixture-expired',expires=0)
            app.save(c,'one',account)

    def test_directory_scopes_and_no_model_write(self):
        reader = SimpleNamespace(app=app,actor='one',connector_services=set(),
                                 doc={'conversation_judgment':self.choice.return_value})
        tools = registry(directory.tools(reader,lambda handler:handler))
        result = tools['connector_list'].handler({})
        self.assertEqual(len(result),8)
        self.assertNotIn('fixture', json.dumps(result))
        self.assertTrue(tools['connector_status'].handler({'service':'gmail'})['readable'])
        self.assertFalse(tools['connector_status'].handler({'service':'drive'})['readable'])
        self.assertEqual(tools['connector_authorize'].handler({'service':'drive'})['authorization_card']['action'],'google_drive_start')
        self.assertFalse(tools['connector_capabilities'].handler({'service':'gmail'})['direct_read_offered'])
        self.assertFalse(tools['connector_write'].handler({'operation':'slack.message'})['executed'])
        with self.assertRaises(ValueError):
            tools['connector_write'].validate({'operation':'slack.message','consent':'true'})
        with launch_policy.using('personal-v1', ('gmail-read',)):
            self.assertEqual([v['service'] for v in tools['connector_list'].handler({})], ['gmail'])
            self.assertNotIn('authorization_card', tools['connector_authorize'].handler({'service':'drive'}))

    def test_failed_read_keeps_card_without_model_excuses(self):
        with patch.object(google,'gmail_read',return_value={'status':'unavailable'}) as read, patch.object(app,'generate') as generate:
            turn = self.call(self.body).json['turns'][0]
            self.assertEqual(turn['status'],'succeeded')
            self.assertEqual(turn['connection_task']['state'],'failed')
            self.assertIn('Gmail',turn['reply'])
            self.assertNotIn('Goal progress',turn['reply'])
            generate.assert_not_called()
            read.assert_called_once()

    def test_same_turn_refresh_and_metadata_without_card(self):
        self.review_flow(False)

    def test_retry_reviews_only_the_saved_task_and_preserves_original_reply(self):
        self.review_flow(True)

    def test_signed_source_retry_needs_no_new_card(self):
        self.review_flow(True, signed=True)

    def test_paired_turn_survives_reordered_refresh_scopes(self):
        self.body.update(send_scope='current_conversation', send_proof={})
        with patch.object(app.main_chat_send, 'answer', return_value=None) as route:
            self.review_flow(False, returned=GRANTED[::-1])
        route.assert_called_once()

    def test_signed_retry_survives_reordered_refresh_scopes(self):
        self.review_flow(True, signed=True, returned=GRANTED[::-1])

    def test_paired_turn_stops_before_inbox_when_refresh_adds_scope(self):
        self.body.update(send_scope='current_conversation', send_proof={})
        with patch.object(app.main_chat_send, 'answer', return_value=None):
            self.review_flow(False, returned=GRANTED + [google.SCOPE], expect_blocked=True)

    def test_signed_retry_stops_before_inbox_when_refresh_drops_scope(self):
        self.review_flow(True, signed=True, returned=GRANTED[1:], expect_blocked=True)

    def review_flow(self, retry, signed=False, *, returned=None, expect_blocked=False):
        if returned is not None:
            with app.database() as c:
                account = app.account(c, 'one')
                account['google_connection']['scopes'] = GRANTED.copy()
                app.save(c, 'one', account)
        if retry:
            with patch.object(google, 'gmail_read', return_value={'status':'unavailable'}):
                original = self.call(self.body).json
            task = original['turns'][0]['connection_task']
            original_reply = original['turns'][0]['reply']
            self.assertEqual(task['state'], 'failed')
            if signed:
                from guduu_personal.connectors import connector_retry
                with app.database() as c:
                    doc = connector_retry.source(app, c, 'one', self.body['id'], original['thread'])
                    doc['goal_source_device'] = {'device': 'test'}
                    connector_retry.save(app, c, 'one', self.body['id'], doc)
        self.enterContext(patch.dict(os.environ, GUDUU_REQUIRE_LOCAL_PRIVACY='1', PERSONAL_UNIFIED_USAGE='0'))
        self.enterContext(patch.object(privacy_pairing,'required',return_value=True))
        self.enterContext(patch.object(privacy_pairing,'verify_review',return_value={'device':'test'}))
        self.enterContext(patch.object(privacy_pairing,'check_current',return_value=None))
        def model(*args,**kwargs):
            boundary.bind_actor('one',app.ROOT)
            return {'endpoint':'unused','key':'test','model':'test'}
        self.enterContext(patch.object(app,'model_settings',side_effect=model))
        manual = retry and not signed
        cards, approved, sent = {},set(),[]
        slots = set()
        def gateway(op, value):
            if not manual:
                self.assertEqual(op, 'connector-read')
                self.assertNotIn(value['scope'], slots)
                slots.add(value['scope'])
                raw = json.dumps(value['payload'], sort_keys=True, separators=(',', ':')).encode()
                return dict(value, id='receipt', digest=hashlib.sha256(raw).hexdigest(),
                            authority='foreground_inbox', cloud_sent=False)
            if op=='prepare':
                name=value['payload']['operation']
                digest=hashlib.sha256(json.dumps(value['payload'],sort_keys=True,separators=(',',':')).encode()).hexdigest()
                cards[name]=dict(value,id=name,digest=digest,expires_at=9999999999,review_required=True,cloud_sent=False)
                return cards[name]
            if op=='approve':
                approved.add(value['id'])
                return {'approved':True}
            if op=='inspect':
                return dict(digest=cards[value['id']]['digest'],state='approved' if value['id'] in approved else 'pending')
            self.assertEqual(op,'consume')
            name=value['payload']['operation']
            approved.remove(name)
            return cards[name]
        def send(client, request):
            sent.append(request.url.path)
            if request.url.path=='/token':
                data={'access_token':'new-access-fixture','expires_in':3600}
                if returned is not None:
                    data['scope'] = ' '.join(returned)
            elif request.url.path.endswith('messages'):
                data={'messages':[{'id':'aa'}]}
            else:
                data={'snippet':'sample'}
            return google.httpx.Response(200,json=data,request=request)
        self.enterContext(patch.object(boundary,'gateway',side_effect=gateway))
        self.enterContext(patch.object(google.httpx.Client.__bases__[0],'_send_single_request',send))
        async def generate(settings,*args,**kw):
            self.assertEqual(settings['_connector_evidence']['items'][0]['id'],'aa')
            return 'One message.<guduu_task_delivery>{"status":"delivered","evidence_ids":["aa"]}</guduu_task_delivery>',{}
        self.enterContext(patch.object(app,'generate',side_effect=generate))
        if retry:
            request = dict(action='goal_read_resume',revision=original['revision'],thread=original['thread'],
                           source_turn=self.body['id'],goal=task['goal'],goal_revision=task['revision'])
            self.assertEqual(self.call(request).status_code,200)
            response=self.call()
        else:
            response=self.call(self.body)
        for name in (('gmail.inbox','google.refresh') if manual else ()):
            state=response.json
            self.assertEqual(response.status_code,200,state.get('error'))
            turn=state['turns'][0]
            self.assertEqual(turn['status'],'privacy_paused',turn.get('failure_notice'))
            self.assertEqual(turn['privacy_review']['id'],name)
            self.assertEqual(sent,[])
            confirmation=dict(action='privacy_confirm',revision=state['revision'],thread=state['thread'],
                              id=self.body['id'],review_id=name,digest=cards[name]['digest'],device_proof={})
            response=self.call(confirmation)
        turn=response.json['turns'][0]
        self.assertEqual(turn['status'],'succeeded')
        if expect_blocked:
            self.assertEqual(sent, ['/token'])
            self.assertEqual(turn['connection_task']['state'], 'failed')
            return
        self.assertEqual(turn['connection_task']['state'],'completed')
        self.assertEqual(turn['reply'],original_reply if retry else 'One message.')
        if retry:
            self.assertEqual(turn['connection_task']['summary'],'One message.')
        if manual:
            self.call(confirmation)
        else:
            self.assertIsNone(turn.get('privacy_review'))
            self.assertEqual(len(slots), 2)
        self.assertEqual(len(sent),3)
        self.choice.assert_called_once()
