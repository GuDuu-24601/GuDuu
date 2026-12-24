# SPDX-FileCopyrightText: 2026 GUDUUOS INC.
# SPDX-License-Identifier: AGPL-3.0-only
"""Reply revision publication: only the AI's own owner may publish edits."""
import json
import sqlite3
import unittest
from contextlib import contextmanager
from types import SimpleNamespace
from unittest.mock import patch
from guduu_personal.context import reply_revision as subject


class Rejected(Exception):
    def __init__(self, code, status=400):
        super().__init__(code)
        self.code = code


class Response:
    def __init__(self, data):
        self.data = data

    def raise_for_status(self):
        return None

    def json(self):
        return self.data


class FakeClient:
    puts = []

    def __init__(self, headers=None, **kwargs):
        self.token = (headers or {}).get('Authorization', '')

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def get(self, url, params=None):
        if url.endswith('/account/whoami'):
            return Response({'user_id': {'Bearer owner': '@owner:node', 'Bearer other': '@other:node',
                                         'Bearer bot': '@ai:node'}[self.token]})
        if '/relations/' in url:
            return Response({'chunk': []})
        if url.endswith('/event/%24answer'):
            return Response({'type': 'm.room.message', 'sender': '@ai:node', 'content': {
                'msgtype': 'm.text', 'body': 'Answer', 'm.relates_to': {'m.in_reply_to': {'event_id': '$question'}}}})
        if url.endswith('/event/%24question'):
            return Response({'type': 'm.room.message', 'sender': FakeClient.asker, 'content': {'body': 'Q'}})
        raise AssertionError(url)

    def put(self, url, json=None):
        FakeClient.puts.append((self.token, url, json))
        return Response({'event_id': '$edit'})


class ReplyRevisionPublishTests(unittest.TestCase):
    def setUp(self):
        self.db = sqlite3.connect(':memory:')
        self.db.row_factory = sqlite3.Row
        @contextmanager
        def database():
            with self.db:
                yield self.db
        self.app = SimpleNamespace(MATRIX='https://matrix.invalid', Rejected=Rejected, database=database,
            request=SimpleNamespace(headers={}), seal=lambda actor, aad, value: json.dumps(value),
            unseal=lambda actor, aad, value: json.loads(value))
        FakeClient.puts = []
        patch.object(subject.httpx, 'Client', FakeClient).start()
        patch.object(subject.channel_identity, 'actor_for', side_effect=lambda app, user: 'actor:' + user).start()
        patch.object(subject.channel_identity, 'guard').start()
        patch.object(subject.channel_identity, 'registry',
                     return_value=[{'user_id': '@ai:node', 'owner': '@owner:node'}]).start()
        self.credential = patch.object(subject.channel_identity, 'credential',
                                       return_value={'user_id': '@ai:node', 'access_token': 'bot'}).start()
        self.addCleanup(patch.stopall)
        self.addCleanup(self.db.close)
        self.db.execute('CREATE TABLE personal_channel_replies (actor TEXT, room TEXT, event TEXT, document TEXT)')
        self.db.execute('INSERT INTO personal_channel_replies VALUES (?,?,?,?)', ('actor:@owner:node', '!room:node',
                        '$question', json.dumps({'reply_event': '$answer', 'reply': 'Answer'})))
        self.body = {'action': 'reply_revision_publish', 'revision': 'a' * 32, 'room': '!room:node',
                     'event': '$answer', 'text': 'Revised', 'expected': ''}

    def test_owner_may_publish_revision_of_own_ai_reply(self):
        FakeClient.asker = '@owner:node'
        self.app.request.headers = {'Authorization': 'Bearer owner'}
        self.assertEqual(subject.publish(self.app, 'actor:@owner:node', self.body), {'event_id': '$edit'})
        self.assertEqual(len(FakeClient.puts), 1)
        self.assertEqual(FakeClient.puts[0][0], 'Bearer bot')
        saved = json.loads(self.db.execute('SELECT document FROM personal_channel_replies').fetchone()[0])
        self.assertEqual(saved['reply'], 'Revised')

    def test_non_owner_cannot_use_another_accounts_ai_credential(self):
        FakeClient.asker = '@other:node'
        self.app.request.headers = {'Authorization': 'Bearer other'}
        with self.assertRaises(Rejected) as error:
            subject.publish(self.app, 'actor:@other:node', self.body)
        self.assertEqual(error.exception.code, 'FORBIDDEN')
        self.credential.assert_not_called()
        self.assertEqual(FakeClient.puts, [])
        saved = json.loads(self.db.execute('SELECT document FROM personal_channel_replies').fetchone()[0])
        self.assertEqual(saved['reply'], 'Answer')
        self.assertIsNone(self.db.execute(
            "SELECT name FROM sqlite_master WHERE name='personal_reply_publications'").fetchone())


if __name__ == '__main__':
    unittest.main()
