# SPDX-FileCopyrightText: 2026 GUDUUOS INC.
# SPDX-License-Identifier: AGPL-3.0-only
"""Owner/thread isolation and legacy fallback regression cases. Not auto-executed."""
import base64
from contextlib import contextmanager
import hashlib
import json
import sqlite3
import unittest
from guduu_personal.files import attachments

class Rejected(Exception):
    def __init__(self, code, status=400): self.code, self.status = code, status

class AttachmentDownload(unittest.TestCase):
    def setUp(self):
        self.c = sqlite3.connect(':memory:'); self.c.row_factory = sqlite3.Row
        attachments.install(self.c)
        self.c.execute('CREATE TABLE turns(actor TEXT,thread TEXT,id TEXT)')
        self.actor, self.thread, self.id = 'owner', 'a'*32, 'b'*32
        self.Rejected = Rejected
        self.doc = {'id':self.id,'name':'sample.pdf','kind':'pdf','original':base64.b64encode(b'%PDF-example').decode(),'size':12,'digest':hashlib.sha256(b'%PDF-example').hexdigest()}
    def tearDown(self): self.c.close()
    @contextmanager
    def database(self): yield self.c
    def account(self,c,actor): return {'revision':'r1','thread':self.thread}
    def identify(self): return self.actor
    def snapshot(self,c,actor): return {}
    def unseal(self,actor,key,doc): return json.loads(doc)
    def save(self,actor=None):
        self.c.execute('INSERT INTO attachments VALUES (?,?,?,?,?,?)',(actor or self.actor,self.id,self.thread,'',0,json.dumps(self.doc)))
    def read(self,**changes):
        body={'action':'attachment_download','revision':'r1','thread':self.thread,'id':self.id};body.update(changes)
        return attachments.download(self,self.actor,body)['attachment_download']
    def test_original_is_owned_and_unchanged(self):
        self.save(); item=self.read()
        self.assertEqual(base64.b64decode(item['content']),b'%PDF-example')
        self.assertEqual(item['rendition'],'original')
    def test_other_owner_is_not_readable(self):
        self.save('someone-else')
        with self.assertRaises(Rejected): self.read()
    def test_other_thread_or_revision_is_rejected(self):
        self.save()
        for change in ({'thread':'c'*32},{'revision':'old'}):
            with self.assertRaises(Rejected): self.read(**change)
    def test_damaged_original_is_not_returned(self):
        self.doc['digest']='0'*64;self.save()
        with self.assertRaises(Rejected): self.read()
    def test_legacy_text_is_explicit_derivative(self):
        self.doc.pop('original');self.doc['pages']=[{'text':'saved text'}];self.save()
        item=self.read();self.assertEqual(item['name'],'sample.pdf.txt');self.assertEqual(item['rendition'],'extracted_text')
    def test_metadata_and_model_context_never_include_original(self):
        self.assertNotIn('original',attachments.metadata(self.doc))
        self.assertNotIn('original',attachments.context([self.doc])[0])
