# SPDX-FileCopyrightText: 2026 GUDUUOS INC.
# SPDX-License-Identifier: AGPL-3.0-only
"""Search cases authored for owner-delegated execution; no live services or models."""
import json
import sqlite3
import unittest
from contextlib import contextmanager
from types import SimpleNamespace
from guduu_personal.files import personal_library


class Library(unittest.TestCase):
    def setUp(self):
        self.c = sqlite3.connect(':memory:');self.c.row_factory = sqlite3.Row
        self.c.execute('CREATE TABLE turns(actor,id,thread,status,created,document)')
        self.c.execute('CREATE TABLE conversations(actor,id,document)')
        @contextmanager
        def database():
            yield self.c
        def unseal(actor, kind, raw):
            a, k, value = json.loads(raw)
            if (a, k) != (actor, kind):raise ValueError('scope')
            return value
        self.app = SimpleNamespace(database=database, unseal=unseal, identify=lambda: 'owner', Rejected=lambda *args: ValueError(args))
        self.thread = 'a' * 32
        for actor in ('owner', 'other'):
            self.c.execute('INSERT INTO conversations VALUES (?,?,?)', (actor, self.thread, json.dumps([actor, 'thread:' + self.thread, {'title':'Research'}])))

    def tearDown(self):self.c.close()

    def add(self, number, text, actor='owner', status='succeeded', **extra):
        identifier = f'{number:032x}'
        self.c.execute('INSERT INTO turns VALUES (?,?,?,?,?,?)', (actor, identifier, self.thread, status, number, json.dumps([actor, identifier, {'text':text, 'reply':'', **extra}])))

    def read(self, mode='search', query='needle', cursor=None):
        return personal_library.read(self.app, 'owner', {'action':'personal_library','revision':'','mode':mode,'query':query,'cursor':cursor})['personal_library']

    def test_saved_query_scopes_and_paginates_history(self):
        from guduu_personal.files import library_collections
        library_collections.install(self.c)
        for n in range(1, 130): self.add(n, 'needle')
        folder = 'f'*32
        saved = {'bookmarks': [{'turn':f'{n:032x}', 'folder':folder if n < 10 else ''} for n in range(1, 26)]}
        self.c.execute('INSERT INTO library_collections VALUES (?,?,?)', ('owner','r',json.dumps(['owner',library_collections.KIND,saved])))
        def read(collection, cursor=None):
            return personal_library.read(self.app,'owner',{'action':'personal_library','revision':'','mode':'files','query':'','cursor':cursor,'collection':collection})['personal_library']
        first = read('saved'); second = read('saved',first['next_cursor'])
        self.assertEqual((len(first['items']),len(second['items'])),(20,5))
        self.assertEqual(len(read(folder)['items']),9)
        self.assertEqual(read('e'*32)['items'],[])
        self.c.execute('DELETE FROM conversations WHERE actor=?',('owner',))
        self.assertEqual(read('saved')['items'],[])

    def test_owner_scope_and_real_body_match(self):
        self.add(1, 'A needle in the body');self.add(2, 'secret needle', actor='other')
        result = self.read()
        self.assertEqual(len(result['items']), 1)
        self.assertEqual(result['items'][0]['excerpt'], 'A needle in the body')

    def test_files_only_names_not_embedded_bytes_or_failed_outputs(self):
        self.add(1, 'request', generated_file={'name':'report.docx', 'content':'needle hidden binary'})
        self.add(2, 'request', status='uncertain', generated_file={'name':'needle.docx'})
        self.assertEqual(self.read()['items'], [])
        files = self.read(mode='files', query='report')['items']
        self.assertEqual(files[0]['files'], ['report.docx'])
        self.assertNotIn('content', json.dumps(files))

    def test_upload_names_searchable_even_if_reply_failed(self):
        self.add(1, 'request', status='uncertain', attachments=[{'id':'b'*32,'name':'budget.pdf','content':'secret bytes'}])
        self.add(2, 'request', actor='other', attachments=[{'name':'private-budget.pdf'}])
        rows = self.read(mode='files', query='budget')['items']
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]['uploads'], ['budget.pdf'])
        self.assertEqual(rows[0]['files'], [])
        self.assertNotIn('secret bytes', json.dumps(rows))
        self.assertEqual(len(self.read(query='budget')['items']), 1)

    def test_generated_edit_sources_not_mislabeled_as_uploads(self):
        self.add(1, 'request', attachments=[{'name':'edit.png','source_turn':'b'*32}])
        self.assertEqual(self.read(mode='files', query='')['items'], [])

    def test_removed_conversation_excluded(self):
        self.add(1, 'request', attachments=[{'name':'budget.pdf'}])
        self.c.execute('DELETE FROM conversations WHERE actor=?', ('owner',))
        self.assertEqual(self.read(mode='files', query='')['items'], [])

    def test_search_pages_do_not_skip_matches(self):
        for n in range(1, 26):self.add(n, 'needle')
        first = self.read();second = self.read(cursor=first['next_cursor'])
        self.assertEqual((len(first['items']), len(second['items'])), (20, 5))
        self.assertFalse(set(v['turn'] for v in first['items']) & set(v['turn'] for v in second['items']))
        self.assertIsNone(second['next_cursor'])

    def test_empty_scan_page_keeps_history_cursor(self):
        self.add(1, 'needle')
        for n in range(2, 104):self.add(n, 'unrelated')
        first = self.read()
        self.assertEqual(first['items'], [])
        self.assertIsNotNone(first['next_cursor'])
        self.assertEqual(len(self.read(cursor=first['next_cursor'])['items']), 1)

    def test_identity_change_or_forged_cursor_rejected(self):
        with self.assertRaises(ValueError):self.read(cursor=[float('nan'), 'a'*32])
        self.app.identify = lambda: 'other'
        with self.assertRaises(ValueError):self.read()


if __name__ == '__main__':unittest.main()
