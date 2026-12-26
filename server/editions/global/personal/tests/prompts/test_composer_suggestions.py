# SPDX-FileCopyrightText: 2026 GUDUUOS INC.
# SPDX-License-Identifier: AGPL-3.0-only
"""Isolated regression cases. No network, credentials or model calls; owner-run."""
import json
import sqlite3
import unittest
from contextlib import contextmanager
from types import SimpleNamespace
from unittest.mock import Mock, patch
from guduu_personal.prompts import composer_suggestions as subject


class Rejected(Exception):
    def __init__(self, code, status=400):
        self.code = code


class ComposerSuggestionTests(unittest.TestCase):
    def setUp(self):
        self.db = sqlite3.connect(':memory:')
        self.db.row_factory = sqlite3.Row
        @contextmanager
        def database():
            with self.db:
                yield self.db
        self.app = SimpleNamespace(OPTIONAL_DISPATCH=frozenset(['composer']), WEEKLY_USAGE=True, Rejected=Rejected, database=database,
            request=SimpleNamespace(headers={'Authorization': 'Bearer viewer'}),
            account=Mock(return_value={'enabled': True, 'source': 'platform'}), binding=lambda a: 'viewer-settings',
            seal=lambda actor, aad, value: json.dumps(value), unseal=lambda actor, aad, value: json.loads(value),
            model_settings=Mock(side_effect=lambda *args, **kwargs: {'_meter': object(), 'model': 'viewer-main'}))
        self.body = dict(action='composer_suggestion', revision='', mode='message', workspace='!room:node', kind='matrix', room='!room:node', event='$message')
        self.source = patch.object(subject, 'source', return_value=({'message': 'A channel answer'}, 'a' * 64)).start()
        self.http = patch.object(subject.httpx, 'Client').start()
        self.provider = patch.object(subject, 'post', return_value=SimpleNamespace(status_code=200, content=b'{}', json=lambda: {'choices': [{'finish_reason': 'stop', 'message': {'content': '{"next_prompt":"Can you explain that point?"}'}}]})).start()
        self.addCleanup(patch.stopall)
        self.addCleanup(self.db.close)

    def test_style_change_invalidates_cached_suggestion_without_replay(self):
        first = subject.handle(self.app,'viewer',self.body)
        self.assertEqual(first['composer_suggestion']['status'],'succeeded')
        self.app.account.return_value = {'enabled':True,'personalization':{'style':{'tone':'direct'}}}
        second = subject.handle(self.app,'viewer',self.body)
        self.assertEqual(second['composer_suggestion']['status'],'unavailable')
        self.assertEqual(second['composer_suggestion']['text'],'')
        self.assertEqual(self.provider.call_count,1)

    def test_room_suggestion_payload_excludes_private_confirmed_and_semantic_memory(self):
        private='owner private cedar fixture'
        hidden='owner private semantic fixture'
        self.app.account.return_value.update(memories=[dict(id='private',content=private,enabled=True,profile={'kind':'group','name':'private-profile-canary','field':'private-field-canary'})],
            natural_memory={'facts':[dict(id='semantic',key='colour',content=hidden)]})
        result=subject.handle(self.app,'current-viewer',self.body)
        self.assertEqual(result['composer_suggestion']['status'],'succeeded')
        messages=json.dumps(self.provider.call_args.kwargs['messages'])
        self.assertIn('A channel answer',messages)
        self.assertNotIn(private,messages)
        self.assertNotIn(hidden,messages)
        self.assertNotIn('private-profile-canary',messages)
        self.assertNotIn('private-field-canary',messages)

    def test_current_viewer_is_the_only_billing_owner(self):
        result = subject.handle(self.app, 'current-viewer', self.body)
        args, kwargs = self.app.model_settings.call_args
        self.assertEqual(args[0], 'current-viewer')
        self.assertEqual(kwargs['purpose'], 'prompt_suggestion')
        self.assertEqual(result['composer_suggestion']['status'], 'succeeded')

    def test_refresh_and_multiple_composers_reuse_saved_suggestion(self):
        first = subject.handle(self.app, 'viewer', self.body)
        second = subject.handle(self.app, 'viewer', self.body)
        self.assertEqual(first, second)
        self.assertEqual(self.provider.call_count, 1)

    def test_concurrent_duplicate_reads_committed_pending_record(self):
        response = self.provider.return_value
        def during_call(*args, **kwargs):
            duplicate = subject.handle(self.app, 'viewer', self.body)
            self.assertEqual(duplicate['composer_suggestion']['status'], 'pending')
            return response
        self.provider.side_effect = during_call
        subject.handle(self.app, 'viewer', self.body)
        self.assertEqual(self.provider.call_count, 1)

    def test_browser_cannot_choose_billing_owner_or_supply_transcript(self):
        for extra in ({'actor': 'someone-else'}, {'text': 'unverified transcript'}, {'model': 'organization-model'}):
            with self.assertRaises(Rejected):
                subject.handle(self.app, 'viewer', dict(self.body, **extra))
        self.provider.assert_not_called()

    def test_different_viewers_have_separate_results_and_usage(self):
        subject.handle(self.app, 'viewer-one', self.body)
        subject.handle(self.app, 'viewer-two', self.body)
        self.assertEqual([call.args[0] for call in self.app.model_settings.call_args_list], ['viewer-one', 'viewer-two'])
        self.assertEqual(self.provider.call_count, 2)

    def test_uncertain_call_is_not_replayed(self):
        self.provider.side_effect = TimeoutError()
        first = subject.handle(self.app, 'viewer', self.body)
        second = subject.handle(self.app, 'viewer', self.body)
        self.assertEqual(first, second)
        self.assertEqual(first['composer_suggestion']['status'], 'unavailable')
        self.assertEqual(self.provider.call_count, 1)

    def test_metering_required_and_no_canned_fallback(self):
        self.app.WEEKLY_USAGE = False
        with self.assertRaises(Rejected):
            subject.handle(self.app, 'viewer', self.body)
        self.provider.assert_not_called()
        self.app.WEEKLY_USAGE = True
        self.app.model_settings.side_effect = lambda *args, **kwargs: {'model': 'unmetered'}
        result = subject.handle(self.app, 'viewer', self.body)
        self.assertEqual(result['composer_suggestion']['text'], '')
        self.provider.assert_not_called()

    def test_access_revoked_after_generation_discards_result(self):
        self.source.side_effect = [({'message': 'source'}, 'a' * 64), Rejected('FORBIDDEN', 403)]
        result = subject.handle(self.app, 'viewer', self.body)
        self.assertEqual(result['composer_suggestion']['status'], 'unavailable')
        self.assertEqual(result['composer_suggestion']['text'], '')

    def test_cache_still_requires_current_message_access(self):
        subject.handle(self.app, 'viewer', self.body)
        self.source.side_effect = Rejected('FORBIDDEN', 403)
        with self.assertRaises(Rejected):
            subject.handle(self.app, 'viewer', self.body)
        self.assertEqual(self.provider.call_count, 1)


class PrivateChatRefusal(unittest.TestCase):
    def test_private_chat_is_refused_before_its_message_is_read(self):
        for kind, extra in (('direct.v1', {}), ('friend.v1', {}), ('external.v1', {'m.federate': True}), ('', {'m.federate': True})):
            reads = []
            def read(app, http, url, **kwargs):
                reads.append(url)
                if url.endswith('/whoami'):
                    return {'user_id': '@me:node'}
                self.assertTrue(url.endswith('/state'))
                return [{'type': 'm.room.create', 'state_key': '', 'content': {'co.guduu.kind': kind, **extra}},
                        {'type': 'm.room.member', 'state_key': '@me:node', 'content': {'membership': 'join'}}]
            app = SimpleNamespace(MATRIX='https://fixture', Rejected=Rejected,
                channel_identity=SimpleNamespace(actor_for=lambda app, who: 'viewer'))
            with self.subTest(kind=kind), patch.object(subject, 'read_json', side_effect=read), self.assertRaisesRegex(Rejected, 'FORBIDDEN'):
                subject.source(app, None, 'viewer', {'mode': 'message', 'room': '!one:node', 'workspace': '!one:node', 'kind': 'matrix', 'event': '$message'})
            self.assertEqual(len(reads), 2)


if __name__ == '__main__':
    unittest.main()
