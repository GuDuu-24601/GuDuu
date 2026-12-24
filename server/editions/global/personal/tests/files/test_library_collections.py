# SPDX-FileCopyrightText: 2026 GUDUUOS INC.
# SPDX-License-Identifier: AGPL-3.0-only
"""Isolated fixtures; no production accounts, providers or tasks."""
import json
import sqlite3
import unittest
from contextlib import contextmanager
from types import SimpleNamespace
from guduu_personal.files import library_collections as library


class Rejected(Exception):
    def __init__(self, code, status=400): self.code, self.status = code, status


class Collections(unittest.TestCase):
    def setUp(self):
        self.c = sqlite3.connect(':memory:'); self.c.row_factory = sqlite3.Row
        self.c.execute('CREATE TABLE turns(actor,id,thread)')
        self.c.execute('CREATE TABLE conversations(actor,id)')
        library.install(self.c)
        self.turn, self.thread, self.folder = 'a'*32, 'b'*32, 'c'*32
        for actor in ('owner', 'other'):
            self.c.execute('INSERT INTO conversations VALUES (?,?)', (actor, self.thread))
            self.c.execute('INSERT INTO turns VALUES (?,?,?)', (actor, self.turn, self.thread))
        self.c.commit(); self.identity = 'owner'; self.sealed = {}
        @contextmanager
        def database():
            with self.c: yield self.c
        def seal(actor, kind, data):
            token = str(len(self.sealed)); self.sealed[token] = (actor, kind, json.loads(json.dumps(data))); return token
        def unseal(actor, kind, token):
            a, k, value = self.sealed[token]
            if (a, k) != (actor, kind): raise ValueError('scope')
            return json.loads(json.dumps(value))
        self.app = SimpleNamespace(database=database, seal=seal, unseal=unseal, identify=lambda: self.identity, Rejected=Rejected)
    def tearDown(self): self.c.close()
    def read(self, actor='owner'):
        return library.handle(self.app, actor, {'action':'personal_library_collection', 'mode':'read', 'revision':''})['library_collection']
    def write(self, revision='', folders=None, bookmarks=None):
        return library.handle(self.app, 'owner', {'action':'personal_library_collection', 'mode':'write', 'revision':revision,
            'folders':folders if folders is not None else [{'id':self.folder,'name':'Research'}],
            'bookmarks':bookmarks if bookmarks is not None else [{'turn':self.turn,'folder':self.folder}]})['library_collection']
    def test_empty_read_does_not_write(self):
        self.assertEqual(self.read()['bookmarks'], [])
        self.assertEqual(self.c.execute('SELECT count(*) FROM library_collections').fetchone()[0], 0)
    def test_account_scope_and_seal_binding(self):
        result = self.write(); self.assertEqual(len(result['bookmarks']), 1)
        self.assertEqual(self.read(), result)
        self.identity = 'other'; self.assertEqual(self.read('other')['bookmarks'], [])
        self.assertEqual(next(iter(self.sealed.values()))[:2], ('owner', library.KIND))
    def test_duplicate_retry_and_stale_conflict(self):
        first = self.write(); self.assertEqual(self.write()['revision'], first['revision'])
        second = self.write(first['revision'], folders=[{'id':self.folder,'name':'Renamed'}])
        with self.assertRaises(Rejected) as error: self.write(first['revision'])
        self.assertEqual(error.exception.status, 409); self.assertEqual(self.read(), second)
    def test_folder_remove_requires_explicit_reassignment(self):
        first = self.write()
        with self.assertRaises(Rejected): self.write(first['revision'], folders=[])
        result = self.write(first['revision'], folders=[], bookmarks=[{'turn':self.turn,'folder':''}])
        self.assertEqual(result['folders'], []); self.assertEqual(len(result['bookmarks']), 1)
    def test_foreign_or_deleted_resource_rejected(self):
        foreign = 'd'*32
        self.c.execute('INSERT INTO turns VALUES (?,?,?)', ('other',foreign,self.thread)); self.c.commit()
        with self.assertRaises(Rejected): self.write(bookmarks=[{'turn':foreign,'folder':self.folder}])
        first = self.write()
        self.c.execute('DELETE FROM conversations WHERE actor=?',('owner',)); self.c.commit()
        self.assertEqual(self.read()['bookmarks'], [])
        with self.assertRaises(Rejected): self.write(first['revision'])
    def test_identity_change_rolls_back(self):
        self.identity = 'other'
        with self.assertRaises(Rejected): self.write()
        self.identity = 'owner'; self.assertEqual(self.read()['revision'], '')
    def test_duplicate_ids_names_and_invalid_shape(self):
        for folders in [[{'id':self.folder,'name':' '}], [{'id':self.folder,'name':'A'},{'id':'e'*32,'name':'a'}],
                        [{'id':self.folder,'name':'A'},{'id':self.folder,'name':'B'}], [{'id':self.folder,'name':'A','extra':1}]]:
            with self.assertRaises(Rejected): self.write(folders=folders)
        with self.assertRaises(Rejected): self.write(bookmarks=[{'turn':self.turn,'folder':self.folder}]*2)
    def test_bounds(self):
        with self.assertRaises(Rejected): self.write(folders=[{'id':f'{n:032x}','name':str(n)} for n in range(51)])
        with self.assertRaises(Rejected): self.write(bookmarks=[{'turn':f'{n:032x}','folder':''} for n in range(501)])
    def test_unbookmark_does_not_delete_source(self):
        first = self.write(); self.write(first['revision'],bookmarks=[])
        self.assertEqual(self.read()['bookmarks'], [])
        self.assertEqual(self.c.execute('SELECT count(*) FROM turns WHERE actor=?',('owner',)).fetchone()[0], 1)


if __name__ == '__main__': unittest.main()
