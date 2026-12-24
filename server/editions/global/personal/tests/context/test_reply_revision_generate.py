# SPDX-FileCopyrightText: 2026 GUDUUOS INC.
# SPDX-License-Identifier: AGPL-3.0-only
"""Owner-run isolated regression cases; no live network or model calls."""
import json
import sqlite3
import unittest
from contextlib import contextmanager
from types import SimpleNamespace
from unittest.mock import Mock, patch
from guduu_personal.context import reply_revision_generate as subject


class Rejected(Exception):
    def __init__(self, code, status=400):
        self.code = code


class RevisionGenerationTests(unittest.TestCase):
    def test_completed_task_reply_recovers_after_fresh_authorization_without_rebilling(self):
        self.auth.side_effect = ['scope', Rejected('SUGGESTION_SOURCE_UNAVAILABLE'), 'scope', 'scope']
        first = subject.generate(self.app, 'requester', self.body, namespace='task-agent')['revision_generation']
        self.assertEqual((first['state'], first['text'], first['billing']), ('uncertain', '', 'reported'))
        restored = subject.generate(self.app, 'requester', self.body, namespace='task-agent')['revision_generation']
        self.assertEqual(restored['state'], 'succeeded')
        self.assertEqual(restored['text'], '{"reply":"Revised","plan":null}')
        self.assertEqual(restored['usage'], first['usage'])
        self.assertEqual(restored, subject.generate(self.app, 'requester', self.body, namespace='task-agent')['revision_generation'])
        self.assertEqual(self.provider.call_count, 1)
        self.assertEqual(self.app.model_settings.call_count, 1)

    def test_held_reply_cannot_cross_changed_scope_or_settings(self):
        self.auth.side_effect = ['scope', Rejected('SUGGESTION_SOURCE_UNAVAILABLE'), 'other', 'scope']
        subject.generate(self.app, 'requester', self.body, namespace='task-agent')
        with self.assertRaises(Rejected):
            subject.generate(self.app, 'requester', self.body, namespace='task-agent')
        self.app.binding = lambda a: 'changed'
        with self.assertRaises(Rejected):
            subject.generate(self.app, 'requester', self.body, namespace='task-agent')
        self.assertEqual(self.provider.call_count, 1)

    def test_revoked_task_reply_is_not_recoverable(self):
        self.auth.side_effect = ['scope', Rejected('FORBIDDEN'), 'scope']
        first = subject.generate(self.app, 'requester', self.body, namespace='task-agent')
        self.assertEqual(first, subject.generate(self.app, 'requester', self.body, namespace='task-agent'))
        self.assertNotIn('authorization_pending_result', json.loads(self.db.execute('SELECT document FROM personal_reply_generations').fetchone()[0]))
        self.assertEqual(self.provider.call_count, 1)

    def setUp(self):
        self.db = sqlite3.connect(':memory:')
        self.db.row_factory = sqlite3.Row
        @contextmanager
        def database():
            with self.db:
                yield self.db
        self.meter = SimpleNamespace(dispatched=False)
        self.app = SimpleNamespace(OPTIONAL_DISPATCH=frozenset(['revision']), WEEKLY_USAGE=True, Rejected=Rejected, database=database,
            request=SimpleNamespace(headers={'Authorization': 'Bearer viewer'}),
            account=Mock(return_value={'enabled': True}), binding=lambda a: 'settings',
            seal=lambda actor, aad, value: json.dumps(value), unseal=lambda actor, aad, value: json.loads(value),
            model_settings=Mock(side_effect=lambda *a, **k: {'_meter': self.meter, 'model': 'personal-main-model'}))
        self.body = dict(action='reply_revision_generate', revision='a'*32,
            room='!room:node', event='$answer', kind='matrix', prompt='Revise the answer')
        self.auth = patch.object(subject, 'authorize', return_value='scope').start()
        patch.object(subject.httpx, 'Client').start()
        def reply(*a, **k):
            self.sent_settings = dict(a[1])
            self.meter.dispatched = True
            return SimpleNamespace(status_code=200, content=b'{}', json=lambda: {
                'usage': {'prompt_tokens': 20, 'completion_tokens': 10, 'total_tokens': 30},
                'choices': [{'finish_reason': 'stop', 'message': {'content': '{"reply":"Revised","plan":null}'}}]})
        self.provider = patch.object(subject, 'post', side_effect=reply).start()
        self.addCleanup(patch.stopall)
        self.addCleanup(self.db.close)

    def test_agent_document_envelope_preserves_byte_bound_and_planner_limit(self):
        payload = dict(self.body, prompt='a' * 24000)
        self.app.WEEKLY_USAGE = False
        with patch.object(subject.apple_sandbox_usage, 'enabled', return_value=False), patch.object(subject.development_tokens, 'enabled', return_value=False):
            for namespace, prompt, expected in [
                ('task-agent', payload['prompt'], 'PERSONAL_REVISION_UNAVAILABLE'),
                ('task-agent', '中' * 11000, 'INVALID_REQUEST'),
                ('task-agent', 'a' * 32001, 'INVALID_REQUEST'),
                ('task-conversation', payload['prompt'], 'INVALID_REQUEST')]:
                with self.subTest(namespace=namespace, length=len(prompt)), self.assertRaises(Rejected) as error:
                    subject.generate(self.app, 'requester', dict(payload, prompt=prompt), namespace=namespace)
                self.assertEqual(error.exception.code, expected)
        self.provider.assert_not_called()

    def test_sandbox_admission_uses_existing_meter_and_does_not_replay(self):
        self.app.WEEKLY_USAGE = False
        with patch.object(subject.apple_sandbox_usage, 'enabled', return_value=True), patch.object(subject.development_tokens, 'enabled', return_value=False):
            first = subject.generate(self.app, 'requester', self.body)
            second = subject.generate(self.app, 'requester', self.body)
        self.assertEqual(first, second)
        self.assertEqual(first['revision_generation']['billing'], 'reported')
        self.assertEqual(self.provider.call_count, 1)

    def test_no_eligible_meter_rejects_before_model_or_receipt(self):
        self.app.WEEKLY_USAGE = False
        with patch.object(subject.apple_sandbox_usage, 'enabled', return_value=False), patch.object(subject.development_tokens, 'enabled', return_value=False):
            with self.assertRaises(Rejected) as error:
                subject.generate(self.app, 'requester', self.body)
        self.assertEqual(error.exception.code, 'PERSONAL_REVISION_UNAVAILABLE')
        self.provider.assert_not_called()
        self.app.model_settings.assert_not_called()

    def test_sandbox_admission_does_not_bypass_exhausted_meter(self):
        self.app.WEEKLY_USAGE = False
        self.app.model_settings.side_effect = subject.UsageError('MODEL_QUOTA_EXCEEDED')
        with patch.object(subject.apple_sandbox_usage, 'enabled', return_value=True), patch.object(subject.development_tokens, 'enabled', return_value=False):
            result = subject.generate(self.app, 'requester', self.body)['revision_generation']
        self.assertEqual(result['state'], 'uncertain')
        self.assertEqual(result['billing'], 'not_sent')
        self.provider.assert_not_called()

    def test_scoped_context_change_during_generation_discards_reply(self):
        original = self.provider.side_effect
        def changed(*a, **kw):
            response = original(*a, **kw)
            self.app.account.return_value = {'enabled':True,'room_memories':{'!room:node':{'memories':[],'suggestions_enabled':False}}}
            return response
        self.provider.side_effect = changed
        result = subject.generate(self.app,'requester',self.body,namespace='task-conversation')['revision_generation']
        self.assertEqual(result['state'],'uncertain')
        self.assertEqual(result['text'],'')
        self.assertEqual(result['usage']['total_tokens'],30)

    def test_requester_settings_weekly_meter_and_usage(self):
        result = subject.generate(self.app, 'requester', self.body)['revision_generation']
        args, kwargs = self.app.model_settings.call_args
        self.assertEqual(args[0], 'requester')
        self.assertEqual(kwargs['purpose'], 'reply_revision')
        self.assertEqual(result['model'], 'personal-main-model')
        self.assertEqual(result['billing'], 'reported')
        self.assertEqual(result['usage']['total_tokens'], 30)
        self.assertEqual(result['state'], 'succeeded')

    def test_same_request_never_calls_model_twice(self):
        first = subject.generate(self.app, 'requester', self.body)
        self.assertEqual(first, subject.generate(self.app, 'requester', self.body))
        self.assertEqual(self.provider.call_count, 1)
        with self.assertRaises(Rejected):
            subject.generate(self.app, 'requester', dict(self.body, prompt='Changed'))
        self.assertEqual(self.provider.call_count, 1)

    def test_task_decisions_reserve_reasoning_and_json_budget(self):
        for namespace in ('task-conversation', 'task-agent'):
            subject.generate(self.app, 'requester', self.body, namespace=namespace)
            self.assertTrue(self.sent_settings['_task_instruction'])
            self.assertEqual(self.provider.call_args.kwargs['max_tokens'], 8192)
            self.assertIn(subject.httpx.Client.call_args.kwargs['timeout'], (100, 200))  # Installed task deadline is 200; preserve both supported builds.
        subject.generate(self.app, 'requester', self.body)
        self.assertNotIn('_task_instruction', self.sent_settings)
        self.assertEqual(self.provider.call_args.kwargs['max_tokens'], 2048)
        self.assertEqual(subject.httpx.Client.call_args.kwargs['timeout'], 35)

    def test_truncated_decision_keeps_usage_and_is_never_executed_or_replayed(self):
        def truncated(*args, **kwargs):
            self.meter.dispatched = True
            return SimpleNamespace(status_code=200, content=b'{}', json=lambda: {
                'usage': {'prompt_tokens': 1500, 'completion_tokens': 8192, 'total_tokens': 9692},
                'choices': [{'finish_reason': 'length', 'message': {'content': '{"action":"execute"'}}]})
        self.provider.side_effect = truncated
        result = subject.generate(self.app, 'requester', self.body, namespace='task-agent')
        self.assertEqual(result['revision_generation']['state'], 'uncertain')
        self.assertEqual(result['revision_generation']['text'], '')
        self.assertEqual(result['revision_generation']['usage']['output_tokens'], 8192)
        self.assertEqual(result, subject.generate(self.app, 'requester', self.body, namespace='task-agent'))
        self.assertEqual(self.provider.call_count, 1)

    def test_ownership_is_not_client_selectable(self):
        with self.assertRaises(Rejected):
            subject.generate(self.app, 'requester', dict(self.body, actor='other'))
        self.provider.assert_not_called()

    def test_weekly_meter_required(self):
        self.app.WEEKLY_USAGE = False
        with self.assertRaises(Rejected):
            subject.generate(self.app, 'requester', self.body)
        self.app.WEEKLY_USAGE = True
        self.app.model_settings.side_effect = lambda *a, **k: {'model': 'unmetered'}
        result = subject.generate(self.app, 'requester', self.body)['revision_generation']
        self.assertEqual(result['billing'], 'not_sent')
        self.assertEqual(result['state'], 'uncertain')
        self.provider.assert_not_called()

    def test_revoked_access_discards_answer_but_retains_usage(self):
        self.auth.side_effect = ['scope', Rejected('FORBIDDEN', 403)]
        result = subject.generate(self.app, 'requester', self.body)['revision_generation']
        self.assertEqual(result['text'], '')
        self.assertEqual(result['state'], 'uncertain')
        self.assertEqual(result['usage']['total_tokens'], 30)

    def test_timeout_never_replays_or_claims_free_usage(self):
        def timeout(*a, **k):
            self.meter.dispatched = True
            raise TimeoutError()
        self.provider.side_effect = timeout
        first = subject.generate(self.app, 'requester', self.body)
        self.assertEqual(first['revision_generation']['billing'], 'unknown')
        self.assertEqual(first, subject.generate(self.app, 'requester', self.body))
        self.assertEqual(self.provider.call_count, 1)

    def test_saved_task_reply_reauthorizes_without_second_model_call(self):
        self.auth.side_effect = ['scope', Rejected('SUGGESTION_SOURCE_UNAVAILABLE', 409), 'scope']
        first = subject.generate(self.app, 'requester', self.body, namespace='task-conversation')['revision_generation']
        self.assertTrue(first['authorization_pending'])
        self.assertEqual(first['text'], '')
        recovered = subject.generate(self.app, 'requester', dict(self.body, cached_only=True), namespace='task-conversation')['revision_generation']
        self.assertEqual(recovered['state'], 'succeeded')
        self.assertNotIn('authorization_pending', recovered)
        self.assertEqual(recovered['usage'], first['usage'])
        self.assertEqual(self.provider.call_count, 1)

    def test_cached_only_missing_result_never_dispatches(self):
        with self.assertRaises(Rejected) as error:
            subject.generate(self.app, 'requester', dict(self.body, cached_only=True), namespace='task-conversation')
        self.assertEqual(error.exception.code, 'TASK_RESULT_UNAVAILABLE')
        self.provider.assert_not_called()
        self.app.model_settings.assert_not_called()

    def test_held_reply_cannot_cross_changed_scope(self):
        self.auth.side_effect = ['scope', Rejected('SUGGESTION_SOURCE_UNAVAILABLE', 409), 'different']
        subject.generate(self.app, 'requester', self.body, namespace='task-conversation')
        with self.assertRaises(Rejected) as error:
            subject.generate(self.app, 'requester', dict(self.body, cached_only=True), namespace='task-conversation')
        self.assertEqual(error.exception.code, 'TASK_CHANGED')
        self.assertEqual(self.provider.call_count, 1)


class SelectionCheckpointTests(unittest.TestCase):
    setUp = RevisionGenerationTests.setUp
    def selected_then_unavailable(self):
        from guduu_personal.context import conversation_judgment
        self.body['prompt']=json.dumps({'latest':'Correct the saved template','history':[]})
        def choose(settings,*args,**kwargs):
            settings['_meter'].dispatched=True
            kwargs['observe_usage']({'prompt_tokens':7,'completion_tokens':3,'total_tokens':10})
            return conversation_judgment.fallback()
        self.choose=patch.object(conversation_judgment,'choose',side_effect=choose).start()
        self.auth.side_effect=['scope',Rejected('SUGGESTION_SOURCE_UNAVAILABLE',409)]
        first=subject.generate(self.app,'requester',self.body,namespace='task-agent',semantic=True)['revision_generation']
        self.assertTrue(first['selection_pending'])
        self.assertEqual(first['usage']['total_tokens'],10)
        self.provider.assert_not_called()
        return first

    def test_selection_recovery_never_repeats_selection_or_double_counts_usage(self):
        first=self.selected_then_unavailable()
        self.auth.side_effect=None;self.auth.return_value='scope'
        cached=subject.generate(self.app,'requester',dict(self.body,cached_only=True),namespace='task-agent',semantic=True)['revision_generation']
        self.assertEqual(cached,first);self.provider.assert_not_called()
        result=subject.generate(self.app,'requester',self.body,namespace='task-agent',semantic=True)['revision_generation']
        self.assertEqual(result['state'],'succeeded')
        self.assertEqual(result['usage']['total_tokens'],40)
        self.assertEqual(self.choose.call_count,1);self.assertEqual(self.provider.call_count,1)
        again=subject.generate(self.app,'requester',self.body,namespace='task-agent',semantic=True)['revision_generation']
        self.assertEqual(again,result);self.assertEqual(self.provider.call_count,1)

    def test_selection_checkpoint_rejects_changed_scope_and_prompt(self):
        self.selected_then_unavailable()
        self.auth.side_effect=None;self.auth.return_value='different'
        with self.assertRaises(Rejected):
            subject.generate(self.app,'requester',self.body,namespace='task-agent',semantic=True)
        self.auth.return_value='scope'
        with self.assertRaises(Rejected):
            subject.generate(self.app,'requester',dict(self.body,prompt='changed'),namespace='task-agent',semantic=True)
        self.provider.assert_not_called();self.assertEqual(self.choose.call_count,1)

    def test_revoked_selection_access_is_not_recoverable(self):
        from guduu_personal.context import conversation_judgment
        self.body['prompt']=json.dumps({'latest':'Test','history':[]})
        self.auth.side_effect=['scope',Rejected('FORBIDDEN',403)]
        with patch.object(conversation_judgment,'choose',return_value=conversation_judgment.fallback()):
            result=subject.generate(self.app,'requester',self.body,namespace='task-agent',semantic=True)['revision_generation']
        self.assertNotIn('selection_pending',result)
        self.provider.assert_not_called()


class PrivateChatRefusal(unittest.TestCase):
    def test_private_chat_is_refused_before_its_message_is_read(self):
        for kind in ('direct.v1', 'friend.v1'):
            reads = []
            def read(app, http, url, **kwargs):
                reads.append(url)
                if url.endswith('/whoami'):
                    return {'user_id': '@me:node'}
                self.assertTrue(url.endswith('/state'))
                return [{'type': 'm.room.create', 'state_key': '', 'content': {'co.guduu.kind': kind}},
                        {'type': 'm.room.member', 'state_key': '@me:node', 'content': {'membership': 'join'}}]
            app = SimpleNamespace(MATRIX='https://fixture', Rejected=Rejected,
                channel_identity=SimpleNamespace(actor_for=lambda app, who: 'viewer'))
            with self.subTest(kind=kind), patch.object(subject, 'read_json', side_effect=read), self.assertRaisesRegex(Rejected, 'FORBIDDEN'):
                subject.authorize(app, None, 'viewer', {'room': '!one:node', 'event': '$answer', 'kind': 'matrix'})
            self.assertEqual(len(reads), 2)
