# SPDX-FileCopyrightText: 2026 GUDUUOS INC.
# SPDX-License-Identifier: AGPL-3.0-only
"""Owner-run isolated process delivery cases. No model or real network."""
import json
import sqlite3
import unittest
from contextlib import contextmanager
from types import SimpleNamespace
from unittest.mock import Mock, patch
from guduu_personal.channel import channel_process_outbox as subject


class OutboxTests(unittest.TestCase):
    def setUp(self):
        self.db = sqlite3.connect(':memory:')
        self.db.row_factory = sqlite3.Row
        @contextmanager
        def database():
            with self.db:
                yield self.db
        self.app = SimpleNamespace(database=database, MATRIX='https://matrix.invalid',
            seal=lambda actor, aad, value: json.dumps(value), unseal=lambda actor, aad, value: json.loads(value),
            account=lambda *a: {'enabled': True})
        subject.install(self.db)
        self.db.execute('CREATE TABLE personal_channel_bindings (actor TEXT, room TEXT, document TEXT)')
        self.db.execute('INSERT INTO personal_channel_bindings VALUES (?,?,?)',
            ('owner', '!room', json.dumps(dict(state='joined', owner='@owner', user_id='@robot'))))
        self.outbox = subject.ProcessOutbox(self.app, 'owner', '!room', '$source', 'run', '@robot', 'scope')
        self.http = Mock()
        self.http.get.return_value.json.return_value = dict(event_id='$source', type='m.room.message', content={})
        self.guard = Mock()
        patch.object(subject.channel_scope, 'require_same').start()
        self.addCleanup(patch.stopall)
        self.addCleanup(self.db.close)

    def due(self):
        self.db.execute('UPDATE personal_channel_process_outbox SET next_at=0')
        self.db.commit()

    def count(self):
        return self.db.execute('SELECT count(*) FROM personal_channel_process_outbox').fetchone()[0]

    def test_failed_delivery_survives_and_reuses_transaction(self):
        steps = [dict(phase='done', at=1000)]
        self.outbox.save(steps)
        self.due()
        self.http.put.side_effect = OSError('offline')
        subject.drain(self.app, self.http, 'owner', '@owner', '@robot', self.guard)
        self.assertEqual(self.count(), 1)
        first = self.http.put.call_args
        self.due()
        self.http.put.side_effect = None
        subject.drain(self.app, self.http, 'owner', '@owner', '@robot', self.guard)
        self.assertEqual(self.http.put.call_args, first)
        self.assertEqual(self.count(), 0)

    def test_old_ack_cannot_remove_newer_snapshot(self):
        first = [dict(phase='generating', at=1000)]
        second = first + [dict(phase='done', at=2000)]
        self.outbox.save(first)
        self.outbox.save(second)
        self.outbox.acknowledge(first)
        self.assertEqual(self.count(), 1)
        self.outbox.acknowledge(second)
        self.assertEqual(self.count(), 0)

    def test_permission_change_prevents_republication(self):
        self.outbox.save([dict(phase='done', at=1000)])
        self.due()
        subject.channel_scope.require_same.side_effect = ValueError('revoked')
        subject.drain(self.app, self.http, 'owner', '@owner', '@robot', self.guard)
        self.http.put.assert_not_called()
        self.assertEqual(self.count(), 1)

    def test_redacted_source_prevents_republication(self):
        self.outbox.save([dict(phase='done', at=1000)])
        self.due()
        self.http.get.return_value.json.return_value = dict(event_id='$source', type='m.room.message', unsigned={'redacted_because': {'event_id': '$redaction'}})
        subject.drain(self.app, self.http, 'owner', '@owner', '@robot', self.guard)
        self.http.put.assert_not_called()
