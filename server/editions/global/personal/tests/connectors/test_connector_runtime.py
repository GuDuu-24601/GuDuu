# SPDX-FileCopyrightText: 2026 GUDUUOS INC.
# SPDX-License-Identifier: AGPL-3.0-only
import json
import pytest
from guduu_personal.connectors import connector_runtime as r
@pytest.fixture
def root(tmp_path,monkeypatch):
 monkeypatch.setattr(r,'ROOT',tmp_path)
 for p in r.PROVIDERS:monkeypatch.setenv('PERSONAL_'+p.upper()+'_CONFIG',str(tmp_path/('legacy-'+p+'.json')))
 return tmp_path

def payload(rev=1):return {'revision':rev,'config':{'enabled':True,'client_id':'test-client-123','redirect_uri':'https://app.guduu.co/personal-ai/notion/callback','scopes':[]},'secret_action':'replace','secret':'fixture-secret-123'}  # gitleaks:allow
def test_atomic_config_idempotency_and_secret_redaction(root):
 v=payload();out=r.apply('notion',v)
 assert out['configured'] and 'fixture-secret' not in json.dumps(out)
 assert r.apply('notion',v)==out
 v['config']['enabled']=False
 with pytest.raises(ValueError):r.apply('notion',v)
 v['revision']=2;assert not r.apply('notion',v)['configured']
 assert (root/'notion.json').stat().st_mode&0o077==0

def test_legacy_secret_preserved(root):
 (root/'legacy-notion.json').write_text(json.dumps({'client_secret':'legacy-secret-123','enabled':True}));(root/'legacy-notion.json').chmod(0o600)  # gitleaks:allow
 v=payload();v.update(secret_action='keep',secret='');r.apply('notion',v)
 assert r.read_config('notion')['client_secret']=='legacy-secret-123'
 v.update(revision=2,secret_action='clear');assert not r.apply('notion',v)['secret_configured']

def test_unsupported_and_bad_callback(root):
 with pytest.raises(ValueError):r.apply('reddit',payload())
 p=payload();p['config']['redirect_uri']='https://evil.test'
 with pytest.raises(ValueError):r.apply('notion',p)

def test_signed_endpoint_replay_wrong_node_and_browser_denied(tmp_path,monkeypatch):
 import hashlib,hmac,secrets,time
 from flask import Flask
 key=b'k'*32;cfg=tmp_path/'auth.json';cfg.write_text(json.dumps({'secret':key.hex(),'audience':'https://app.guduu.co','node_id':'node-a','read_enabled':True}));cfg.chmod(0o600)
 app=Flask(__name__);r.mount(app,tmp_path,str(cfg));c=app.test_client()
 body=json.dumps({'node_id':'node-a','action':'read'},separators=(',',':')).encode();stamp=str(int(time.time()));nonce=secrets.token_hex(16)
 msg='\n'.join([r.DOMAIN,'https://app.guduu.co','POST',r.PATH,stamp,nonce,hashlib.sha256(body).hexdigest()])
 headers={'Content-Type':'application/json','X-GuDuu-Connector-Time':stamp,'X-GuDuu-Connector-Nonce':nonce,'X-GuDuu-Connector-Signature':hmac.new(key,msg.encode(),hashlib.sha256).hexdigest()}
 assert c.post(r.PATH,data=body,headers={**headers,'Origin':'https://app.guduu.co'}).status_code==403
 assert c.post(r.PATH,data=body,headers={**headers,'X-GuDuu-Connector-Signature':'bad'}).status_code==409
 assert c.post(r.PATH,data=body,headers=headers).status_code==200
 assert c.post(r.PATH,data=body,headers=headers).status_code==409
