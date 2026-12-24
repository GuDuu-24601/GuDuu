# SPDX-FileCopyrightText: 2026 GUDUUOS INC.
# SPDX-License-Identifier: AGPL-3.0-only
"""Signed metadata extension gates; synthetic databases only, pending owner execution."""
import hashlib
import hmac
import json
import secrets
import tempfile
import time
import unittest
from pathlib import Path
from flask import Flask
from guduu_usage import Journal
from guduu_usage.admin import mount, PATHS

class SignedBudgetContract(unittest.TestCase):
    def setUp(self):
        self.directory=tempfile.TemporaryDirectory();self.addCleanup(self.directory.cleanup)
        self.root=Path(self.directory.name);self.key=b'k'*32
        self.config=self.root/'config.json'
        self.config.write_text(json.dumps({'secret':self.key.hex(),'audience':'https://example.test'}));self.config.chmod(0o600)
        self.journal=Journal(self.root/'journal.sqlite3');self.journal.install();self.calls=[]
        self.app=Flask(__name__)
        def reader(journal,source,owner,before):
            self.calls.append((source,owner,before));return {'version':1,'owner':owner}
        mount(self.app,lambda source:self.journal,str(self.config),scope='personal',budget_reader=reader)
        self.client=self.app.test_client()
    def request(self,**override):
        data={'action':'read_budget','source':'platform','administrator':'1','owner':'a'*64,'before':None};data.update(override)
        raw=json.dumps(data,separators=(',',':')).encode();stamp=str(int(time.time()));nonce=secrets.token_hex(16)
        message='\n'.join(['guduu-weekly-policy-v1','https://example.test','POST',PATHS['personal'],stamp,nonce,hashlib.sha256(raw).hexdigest()])
        headers={'Content-Type':'application/json','X-GuDuu-Usage-Time':stamp,'X-GuDuu-Usage-Nonce':nonce,'X-GuDuu-Usage-Signature':hmac.new(self.key,message.encode(),hashlib.sha256).hexdigest()}
        return raw,headers
    def enable(self):
        value=json.loads(self.config.read_text());value['budget_read']=True;self.config.write_text(json.dumps(value))
    def test_default_off_and_explicit_enable(self):
        raw,headers=self.request()
        self.assertEqual(self.client.post(PATHS['personal'],data=raw,headers=headers).status_code,403)
        self.assertEqual(self.calls,[])
        self.enable();raw,headers=self.request()
        self.assertEqual(self.client.post(PATHS['personal'],data=raw,headers=headers).status_code,200)
        self.assertEqual(self.calls,[('platform','a'*64,None)])
        self.assertNotEqual(self.client.post(PATHS['personal'],data=raw,headers=headers).status_code,200)
        self.assertEqual(len(self.calls),1)
    def test_browser_origin_and_tampered_payload_cannot_read(self):
        self.enable();raw,headers=self.request()
        self.assertEqual(self.client.post(PATHS['personal'],data=raw,headers={**headers,'Origin':'https://example.test'}).status_code,403)
        self.assertEqual(self.client.post(PATHS['personal'],data=raw.replace(b'a'*64,b'b'*64),headers=headers).status_code,403)
        self.assertEqual(self.calls,[])
if __name__=='__main__':unittest.main()
