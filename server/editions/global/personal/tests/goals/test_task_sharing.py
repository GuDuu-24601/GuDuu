# SPDX-FileCopyrightText: 2026 GUDUUOS INC.
# SPDX-License-Identifier: AGPL-3.0-only
"""Authored regression cases. Do not run without the owner's validation delegation."""
import json
import sqlite3
import unittest
from types import SimpleNamespace
from guduu_personal.goals import task_sharing as sharing


class Sharing(unittest.TestCase):
    def setUp(self):
        self.c = sqlite3.connect(':memory:')
        self.c.row_factory = sqlite3.Row
        sharing.install(self.c)
        def unseal(actor, key, raw):
            a, k, doc = json.loads(raw)
            if (a, k) != (actor, key):
                raise ValueError('scope')
            return doc
        self.app = SimpleNamespace(seal=lambda a,k,d: json.dumps([a,k,d]), unseal=unseal)
        self.context = {'task': {'task_id': 'task'}, 'scope': 'audience-1'}
        self.doc = {'id': 'a'*12, 'task': 'task', 'room': 'room', 'scope': 'audience-1',
                    'version': 1, 'state': 'pending', 'text': '選定的測試文字', 'confirmed': 123}

    def tearDown(self):
        self.c.close()

    def material(self, actor='owner', context=None, room='room'):
        return sharing.material(self.c, self.app, actor, context or self.context, room)

    def save(self):
        sharing.save(self.c, self.app, 'owner', self.doc)

    def test_pending_is_never_in_model_input(self):
        before = self.material()
        self.save()
        self.assertEqual(self.material(), before)

    def test_no_cross_actor_room_task_or_audience(self):
        self.doc.update(state='active', version=2)
        self.save()
        self.assertEqual(self.material()['items'][0]['text'], self.doc['text'])
        self.assertEqual(self.material('other')['items'], [])
        self.assertEqual(self.material(room='other')['items'], [])
        self.assertEqual(self.material(context={'task': {'task_id': 'other'}, 'scope': 'audience-1'})['items'], [])
        self.assertEqual(self.material(context={'task': {'task_id': 'task'}, 'scope': 'audience-2'})['items'], [])
        self.assertIsNone(sharing.read(self.c, self.app, 'other', self.doc['id']))

    def test_revoke_invalidates_generated_and_historical_epoch(self):
        empty = self.material()
        self.doc.update(state='active', version=2)
        self.save()
        generated = self.material()
        self.doc.update(state='revoked', version=3)
        self.save()
        revoked = self.material()
        self.assertEqual(revoked['items'], [])
        self.assertNotEqual(revoked, generated)
        self.assertNotEqual(revoked['epoch'], empty['epoch'])
        # A repeated revoke never changes or reactivates the immutable receipt.
        self.save()
        self.assertEqual(self.material(), revoked)

    def test_grant_payload_excludes_private_source_metadata(self):
        self.doc.update(state='active', version=2, thread='private-thread', turn='private-turn')
        self.save()
        payload = self.material()['items'][0]
        self.assertNotIn('thread', payload)
        self.assertNotIn('turn', payload)
        self.assertNotIn('private-thread', json.dumps(payload))

    def test_exact_confirmation_not_quoted_or_hypothetical(self):
        self.assertEqual(sharing.parse('確認共享 ' + 'a'*12), ('confirm', 'a'*12))
        self.assertEqual(sharing.parse('撤銷共享 ' + 'a'*12), ('revoke', 'a'*12))
        for text in ['如果確認共享 ' + 'a'*12, '不要撤銷共享 ' + 'a'*12, '他說“確認共享 ' + 'a'*12 + '”']:
            self.assertIsNone(sharing.parse(text))
        self.assertEqual(sharing.parse('共享資料到「郵箱任務」：每天只匯總標題'), ('prepare', ('郵箱任務', '每天只匯總標題')))

    def test_source_lookup_and_invalid_citations(self):
        self.doc.update(state='active', version=2)
        self.save()
        result = sharing.channel_command('@bot:test 查看共享資料', [], '@bot:test', self.material())
        self.assertIn(self.doc['text'], result)
        self.assertIn(self.doc['id'], result)
        with self.assertRaises(ValueError):
            sharing.source_footer('【共享來源 invented】', self.material())


if __name__ == '__main__':
    unittest.main()
