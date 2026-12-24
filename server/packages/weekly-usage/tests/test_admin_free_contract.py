# SPDX-FileCopyrightText: 2026 GUDUUOS INC.
# SPDX-License-Identifier: AGPL-3.0-only
"""Signed free-policy contract negative cases; not executed by the author."""
import hashlib,hmac,json,secrets,tempfile,time,unittest
from pathlib import Path
from flask import Flask
from guduu_usage import Journal
from guduu_usage.admin import mount, PATHS

class FreePolicyContract(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.addCleanup(self.tmp.cleanup)
        self.root=Path(self.tmp.name);self.key=b'k'*32;self.config=self.root/'config.json'
        self.config.write_text(json.dumps({'secret':self.key.hex(),'audience':'https://example.test'}));self.config.chmod(0o600)
        journal=Journal(self.root/'usage.sqlite3');journal.install();self.calls=[]
        app=Flask(__name__)
        def handler(action,body):self.calls.append(action);return {'version':1,'revision':'example'}
        mount(app,lambda source:journal,str(self.config),scope='personal',free_admin=handler)
        self.client=app.test_client()
    def send(self,source='platform',origin=False):
        data={'action':'read_free','source':source,'administrator':'1'};raw=json.dumps(data).encode();stamp=str(int(time.time()));nonce=secrets.token_hex(16)
        message='\n'.join(['guduu-weekly-policy-v1','https://example.test','POST',PATHS['personal'],stamp,nonce,hashlib.sha256(raw).hexdigest()])
        headers={'Content-Type':'application/json','X-GuDuu-Usage-Time':stamp,'X-GuDuu-Usage-Nonce':nonce,'X-GuDuu-Usage-Signature':hmac.new(self.key,message.encode(),hashlib.sha256).hexdigest()}
        if origin:headers['Origin']='https://example.test'
        return self.client.post(PATHS['personal'],data=raw,headers=headers)
    def test_opt_in_and_source_and_browser_boundaries(self):
        self.assertEqual(self.send().status_code,403)
        value=json.loads(self.config.read_text());value['free_policy_admin']=True;self.config.write_text(json.dumps(value))
        self.assertEqual(self.send(source='custom').status_code,403)
        self.assertEqual(self.send(origin=True).status_code,403)
        self.assertEqual(self.send().status_code,200)
        self.assertEqual(self.calls,['read_free'])
