# SPDX-FileCopyrightText: 2026 GUDUUOS INC.
# SPDX-License-Identifier: AGPL-3.0-only
"""Reviewed operator changes keep the previous operator until atomic application."""
from uuid import uuid4
import pytest
from sqlalchemy import create_engine,insert,update,select,func
from guduu_node_identity import schema
from guduu_node_identity.federation_store import install_schema as install_federation
from guduu_node_identity.node_admin_control import ReviewedOperators,install,receipts

@pytest.fixture
def controller(tmp_path):
 engine=create_engine('sqlite:///'+str(tmp_path/'identity.db'))
 schema.metadata.create_all(engine);install_federation(engine);install(engine)
 address='guduu'+'a'*39
 with engine.begin() as c:
  c.execute(insert(schema.account).values(address=address,kind='person',custody='node',issuer='example.test',display_name='Test operator',status='active',created_at=1))
  c.execute(insert(schema.email).values(address=address,email='operator@example.test',verified_at=1))
 return ReviewedOperators(engine,'example.test',lambda:{'previous-operator'}),address

def command(**changes):
 return dict(request_id=str(uuid4()),email='operator@example.test',revision=0,reviewer='superadmin-1',reason='Approved operator handover')|changes

def test_atomic_apply_repeat_restart_and_stale(controller):
 api,address=controller;data=command()
 assert api.operators()=={'previous-operator'}
 result=api.apply(data);assert result['applied'] and api.operators()=={address}
 assert api.apply(data)==result
 assert ReviewedOperators(api.engine,'example.test',lambda:{'previous-operator'}).operators()=={address}
 with pytest.raises(ValueError):api.apply(command())
 with pytest.raises(ValueError):api.apply(data|{'reason':'Different request content'})
 with api.engine.connect() as c:assert c.execute(select(func.count()).select_from(receipts)).scalar()==1

@pytest.mark.parametrize('kind',['missing','unverified','inactive','foreign'])
def test_invalid_recipient_never_replaces_existing(controller,kind):
 api,address=controller
 with api.engine.begin() as c:
  if kind=='unverified':c.execute(update(schema.email).values(verified_at=0))
  elif kind=='inactive':c.execute(update(schema.account).values(status='disabled'))
  elif kind=='foreign':c.execute(update(schema.account).values(issuer='another.test'))
 with pytest.raises(ValueError):api.apply(command(email='missing@example.test' if kind=='missing' else 'operator@example.test'))
 assert api.operators()=={'previous-operator'}

def test_signed_apply_rejects_replay_browser_and_disabled_config(controller,tmp_path):
 import hashlib,hmac,json,secrets,time
 from flask import Flask
 from guduu_node_identity.node_admin_control import PATH,DOMAIN
 api,address=controller;key=b'k'*32;origin='https://identity.example.test'
 path=tmp_path/'operator.json';cfg=dict(secret=key.hex(),audience=origin,node_id='test-node',changes_enabled=True)
 path.write_text(json.dumps(cfg));path.chmod(0o600)
 app=Flask(__name__);api.mount(app,str(path));client=app.test_client()
 def signed():
  raw=json.dumps(command()|{'node_id':'test-node'}).encode();stamp=str(int(time.time()));nonce=secrets.token_hex(16)
  message='\n'.join([DOMAIN,origin,'POST',PATH,stamp,nonce,hashlib.sha256(raw).hexdigest()])
  return raw,{'Content-Type':'application/json','X-GuDuu-Admin-Time':stamp,'X-GuDuu-Admin-Nonce':nonce,'X-GuDuu-Admin-Signature':hmac.new(key,message.encode(),hashlib.sha256).hexdigest()}
 raw,headers=signed();assert client.post(PATH,data=raw,headers=headers|{'Origin':origin}).status_code==403
 assert api.operators()=={'previous-operator'}
 assert client.post(PATH,data=raw,headers=headers).status_code==200
 assert client.post(PATH,data=raw,headers=headers).status_code==403
 cfg['changes_enabled']=False;path.write_text(json.dumps(cfg))
 raw,headers=signed();assert client.post(PATH,data=raw,headers=headers).status_code==403
 assert api.operators()=={address}
