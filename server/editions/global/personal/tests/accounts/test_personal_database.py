# SPDX-FileCopyrightText: 2026 GUDUUOS INC.
# SPDX-License-Identifier: AGPL-3.0-only
"""Real SQLite lock, snapshot and rollback contracts, without production data."""
from pathlib import Path
import sqlite3
import tempfile
import unittest
from unittest.mock import Mock, patch
from guduu_personal.accounts import personal_database as store
from guduu_personal.execution import chat_dispatch


class Transactions(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.path = Path(self.temp.name) / 'personal.sqlite3'
        store.enable_wal(self.path)
        with store.transaction(self.path) as c:
            c.execute('CREATE TABLE items(value INTEGER)')
            c.execute('INSERT INTO items VALUES (1)')

    def test_reader_snapshot_does_not_block_writer_and_next_read_sees_commit(self):
        with store.transaction(self.path, readonly=True) as reader:
            self.assertEqual(reader.execute('SELECT value FROM items').fetchone()[0], 1)
            with store.transaction(self.path, timeout=.05) as writer:
                writer.execute('UPDATE items SET value=2')
            self.assertEqual(reader.execute('SELECT value FROM items').fetchone()[0], 1)
        with store.transaction(self.path, readonly=True) as reader:
            self.assertEqual(reader.execute('SELECT value FROM items').fetchone()[0], 2)
            self.assertEqual(reader.execute('PRAGMA journal_mode').fetchone()[0], 'wal')
            self.assertEqual(reader.execute('PRAGMA synchronous').fetchone()[0], 2)

    def test_deferred_refresh_reads_committed_rows_without_reserving_a_writer(self):
        for journal in ("delete", "wal"):
            with self.subTest(journal=journal):
                with sqlite3.connect(self.path) as db:
                    self.assertEqual(db.execute("PRAGMA journal_mode=" + journal).fetchone()[0], journal)
                db.close()
                with store.transaction(self.path) as writer:
                    writer.execute("UPDATE items SET value=9")
                    with store.transaction(self.path, deferred=True, timeout=.05) as reader:
                        self.assertEqual(reader.execute("SELECT value FROM items").fetchone()[0], 1)
                        with self.assertRaises(sqlite3.OperationalError):
                            reader.execute("UPDATE items SET value=7")
                with store.transaction(self.path, deferred=True) as refresh:
                    self.assertEqual(refresh.execute("SELECT value FROM items").fetchone()[0], 9)
                    refresh.execute("UPDATE items SET value=1")

    def test_reader_cannot_write_even_if_query_only_disabled(self):
        with store.transaction(self.path, readonly=True) as reader:
            reader.execute('PRAGMA query_only=OFF')
            with self.assertRaises(sqlite3.OperationalError):
                reader.execute('UPDATE items SET value=2')
        missing = self.path.with_name('missing.sqlite3')
        with self.assertRaises(sqlite3.OperationalError):
            with store.transaction(missing, readonly=True):
                self.fail('must not create missing database')
        self.assertFalse(missing.exists())

    def test_writer_exclusion_and_base_exception_rollback(self):
        with self.assertRaises(KeyboardInterrupt):
            with store.transaction(self.path) as writer:
                writer.execute('UPDATE items SET value=3')
                with self.assertRaises(sqlite3.OperationalError):
                    with store.transaction(self.path, timeout=.01):
                        self.fail('second writer acquired the transaction')
                raise KeyboardInterrupt()
        with store.transaction(self.path) as writer:
            self.assertEqual(writer.execute('SELECT value FROM items').fetchone()[0], 1)

    def test_wal_install_is_idempotent_and_preserves_rows(self):
        store.enable_wal(self.path)
        with store.transaction(self.path, readonly=True) as reader:
            self.assertEqual(reader.execute('SELECT value FROM items').fetchone()[0], 1)


class Dispatch(unittest.TestCase):
    def test_only_registered_connector_prefixes_import_modules(self):
        for action in (None, {}, 'send', 'github_start', 'x', '__import__'):
            with patch.object(chat_dispatch, 'import_module') as load:
                self.assertIsNone(chat_dispatch.connector_handler(action))
                load.assert_not_called()
        for prefix, name in chat_dispatch.CONNECTORS:
            handler = Mock()
            with patch.object(chat_dispatch, 'import_module', return_value=Mock(handle=handler)) as load:
                self.assertIs(chat_dispatch.connector_handler(prefix+'status'), handler)
                load.assert_called_once_with(name)


class ReadRoute(unittest.TestCase):
    def setUp(self):
        import test_sessions as fixture
        self.fixture = fixture
        fixture.Sessions.setUp(self)

    def call(self, *args, **kwargs):
        return self.fixture.Sessions.call(self, *args, **kwargs)

    def test_identity_label_remains_readonly_while_writer_holds_lock(self):
        service = self.fixture.service
        state = self.call().get_json()
        original = service.database
        with original() as writer:
            before = writer.execute('SELECT count(*) FROM accounts').fetchone()[0]
            with patch.object(service, 'database', side_effect=lambda **kw: original(**{**kw, 'timeout': .01})) as transaction:
                response = self.call({'action': 'identity_label', 'revision': state['revision']})
                self.assertEqual(response.status_code, 200)
                transaction.assert_called_once_with(readonly=True)
                other = self.call({'action': 'identity_label', 'revision': ''}, actor='unknown')
                self.assertEqual(other.get_json(), {'name': 'GuDuu'})
            self.assertEqual(writer.execute('SELECT count(*) FROM accounts').fetchone()[0], before)
