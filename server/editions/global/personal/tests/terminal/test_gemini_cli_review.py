# SPDX-FileCopyrightText: 2026 GUDUUOS INC.
# SPDX-License-Identifier: AGPL-3.0-only
"""Admission tests use synthetic identity and a single-use gateway fixture."""
from contextlib import nullcontext
import hashlib
import sys
import time
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch
from guduu_personal.terminal.gemini_cli_review import admit, canonical, SCHEMA


class Rejected(Exception):
    pass


class ReviewAdmissionTests(unittest.TestCase):
    def setUp(self):
        self.account = dict(thread='thread', revision='rev', enabled=True)
        self.host = SimpleNamespace(SERVER='node', Rejected=Rejected,
            database=lambda: nullcontext(None), account=lambda c, actor: self.account)
        self.body = dict(terminal='primary', session='a' * 32)
        self.native = dict(contents=[dict(role='user', parts=[dict(text='synthetic project')])])
        self.records = {}
        self.pairing = SimpleNamespace(required=lambda: True, review=lambda h,c,a,acc,t,card: card,
            verify_review=Mock(return_value={'device': 'fixture'}))
        self.boundary = SimpleNamespace(gateway=self.gateway)
        self.context = patch.multiple('guduu_personal.privacy', privacy_pairing=self.pairing, privacy_boundary=self.boundary, create=True)
        self.context.start(); self.addCleanup(self.context.stop)

    def gateway(self, action, body):
        if action == 'prepare':
            digest = hashlib.sha256(canonical(body['payload']).encode()).hexdigest()
            self.records[body['scope']] = dict(body, id='b' * 32, digest=digest, approved=False, spent=False)
            return dict(body, id='b' * 32, digest=digest, review_required=True, expires_at=time.time()+600)
        record = self.records.get(body['scope'])
        if not record or record['spent']:
            raise Rejected('NO_ADMISSION')
        if action == 'approve':
            if body['id'] != record['id'] or body['digest'] != record['digest']:
                raise Rejected('CHANGED')
            record['approved'] = True
            return {}
        if not record['approved'] or body['payload'] != record['payload']:
            raise Rejected('CHANGED')
        record['spent'] = True
        return dict(id=record['id'], digest=record['digest'], payload=record['payload'])

    def call(self, body=None, actor='actor'):
        return admit(self.host, actor, self.account, body or self.body, self.native,
                     'https://fixture.invalid/v1', 'google/gemini-3.8-flash')

    def approved_body(self):
        pending, admitted = self.call()
        self.assertIsNone(admitted)
        card = pending['privacy_review']
        return dict(self.body, review=dict(id=card['id'], digest=card['digest'], device_proof={'fixture': True}))

    def test_exact_payload_requires_device_proof_and_single_consumption(self):
        body = self.approved_body()
        pending, admitted = self.call(body)
        self.assertIsNone(pending)
        self.assertEqual(admitted, (self.native, {'device': 'fixture'}))
        self.pairing.verify_review.assert_called_once()
        with self.assertRaises(Rejected):
            self.call(body)

    def test_other_actor_session_or_payload_cannot_reuse_confirmation(self):
        body = self.approved_body()
        with self.assertRaises(Rejected): self.call(body, actor='other')
        with self.assertRaises(Rejected): self.call(dict(body, session='c' * 32))
        self.native['contents'][0]['parts'][0]['text'] = 'changed code'
        with self.assertRaises(Rejected): self.call(body)

    def test_revoked_device_cannot_approve_or_consume(self):
        body = self.approved_body()
        self.pairing.verify_review.side_effect = Rejected('DEVICE_REVOKED')
        with self.assertRaises(Rejected): self.call(body)
        self.assertTrue(all(not row['spent'] and not row['approved'] for row in self.records.values()))


if __name__ == '__main__': unittest.main()
