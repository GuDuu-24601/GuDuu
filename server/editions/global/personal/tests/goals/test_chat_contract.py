# SPDX-FileCopyrightText: 2026 GUDUUOS INC.
# SPDX-License-Identifier: AGPL-3.0-only
"""Exercise the real API binding without provider, model or purchase traffic."""
import contextlib
import io
import unittest
from unittest.mock import patch

import test_sessions
from guduu_personal.chat import contract
from guduu_personal.goals import resident_tasks

app = test_sessions.service


class ChatContract(unittest.TestCase):
    call = test_sessions.Sessions.call

    @classmethod
    def setUpClass(cls):
        app.install()
        with app.database() as db:
            resident_tasks.install(db)
        app.identify = lambda: app.request.headers.get('Test-Actor')
        app.bind_read_executor('one')

    def setUp(self):
        from guduu_personal.channel import cooperation_channel as channels
        http = self.enterContext(patch.object(channels.httpx, 'Client'))
        who = http.return_value.__enter__.return_value.get.return_value
        who.status_code = 200
        who.json.return_value = {'user_id':'@one:test.invalid'}
        self.enterContext(patch.object(channels.channel_identity, 'actor_for', return_value='one'))
        self.enterContext(patch.object(channels.channel_identity, 'credential', return_value={'user_id':'@bot:test.invalid'}))
        self.renew = self.enterContext(patch.object(app.github_connection, 'renew', side_effect=AssertionError))
        self.enterContext(patch.object(app, 'platform_settings', return_value={'endpoint':'unused','key':'test','model':'test'}))

    def test_preload(self):
        state = self.call().get_json()
        policy = state['chat_contract']
        self.assertEqual(policy['executor'], 'read-v1')
        self.assertCountEqual(policy['background'], contract.READS)
        self.assertEqual(state['resident_read_version'], 'aggregate-v1')
        for action, fields in contract.READS.items():
            with self.subTest(action=action):
                body = dict(fields, action=action, revision=state['revision'])
                res = self.call(body)
                self.assertEqual(res.status_code, 200, res.get_json())
                self.assertEqual(self.call(body, 'other').status_code, 403)
                for bad in (dict(body, mode='write'), dict(body, settings={}), dict(body, revision=None)):
                    self.assertEqual(self.call(bad).status_code, 403)
        self.renew.assert_not_called()

    def test_denials(self):
        log = io.StringIO()
        with contextlib.redirect_stdout(log):
            for action in ('goal_schedule', 'apple_subscription_catalog', 'apple_subscription_sync',
                           'private-marker', ['private-marker']):
                resp = self.call(dict(action=action, revision='private-marker'))
                self.assertEqual(resp.status_code, 403)
                self.assertIn('X-GuDuu-Request-ID', resp.headers)
            with app.app.test_client() as client:
                for headers in ({'Origin':'https://test.invalid'}, {'Origin':'https://wrong.invalid'}):
                    self.assertEqual(client.post('/personal-ai/api/v1/chat',data='private-marker',headers=headers).status_code,403)
            self.assertEqual(self.call(dict(action='send',revision='',text='private-marker')).status_code,403)
        self.assertNotIn('private-marker',log.getvalue())
        for label in ('action_unavailable','invalid_body','origin','content_type','ai_consent'):
            self.assertIn(label, log.getvalue())

    def test_scope(self):
        self.assertEqual(contract.project(app,'other')['background'], [])
        self.assertEqual(contract.project(object(),'one')['executor'], 'none')
        with self.assertRaises(RuntimeError):
            app.bind_read_executor('other')
        with patch.object(contract.launch_policy,'allowed',return_value=False):
            self.assertEqual(contract.project(app,'one')['background'], [])

    def test_task_with_consent_and_revocation(self):
        from guduu_personal.accounts import ai_data_notice
        from guduu_personal.goals import goal_operations
        from test_chat_execution import ChatExecution
        state = self.call().get_json()
        def consent(value):
            response = self.call(dict(action='ai_data_consent', revision=self.call().json['revision'],
                                      accepted=value, policy_version=ai_data_notice.POLICY))
            self.assertEqual(response.status_code, 200)
        consent(True)
        self.addCleanup(consent, False)
        self.state = test_sessions.Sessions.state.__get__(self)
        self.request = ChatExecution.request.__get__(self)
        with patch.object(goal_operations, 'binding', return_value='fixture'), patch.object(
                goal_operations, 'run', return_value=dict(status='ready',partial=False,items=[])) as io_mock, patch.object(
                app, 'generate', side_effect=AssertionError):
            plan = ChatExecution.send(self,'統計GitHub倉庫數量')
            self.assertEqual(plan['goal_progress']['state'],'proposed')
            self.assertEqual(plan['goal_progress']['goal'],plan['goal_receipt'])
            app.pump_read_executor()
            io_mock.assert_not_called()
            cmd = self.request('確認執行 #'+plan['goal_receipt'][:8])
            for _ in range(2):
                self.assertEqual(self.call(cmd).status_code, 200)
            for _ in range(3):
                app.pump_read_executor()
            io_mock.assert_called_once()
            turn = ChatExecution.send(self,'查看成果')
            self.assertEqual(turn['goal_progress']['state'],'delivered')
            consent(False)
            self.assertEqual(self.call(cmd).status_code,403)
            io_mock.assert_called_once()
