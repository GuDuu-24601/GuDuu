# SPDX-FileCopyrightText: 2026 GUDUUOS INC.
# SPDX-License-Identifier: AGPL-3.0-only
import json
import secrets
from urllib.parse import urlsplit, parse_qs
import pytest
from sqlalchemy import select
from test_social_login import env, config, social_store, finish
from guduu_editions import Capability, EditionAssembly
from guduu_node_identity.web import create_app
from guduu_node_identity.social_admin import PlatformSocialAdmin, signature
from guduu_node_identity.social_login import links
from helpers import ISSUER

KEY=b'p'*32
RETURN='https://console.example/console/settings'
@pytest.fixture
def platform(env):
    h,social,actor=env
    app=create_app(h.settings,h.engine,EditionAssembly('global',{Capability.IDENTITY_POLICY:h.policy,Capability.MESSAGE_DELIVERY:h.mailbox}),
        clock=h.clock,social_login=social,social_admin=PlatformSocialAdmin(KEY,RETURN))
    h.app=app;h.client=app.test_client()
    return env,app.test_client(use_cookies=False)

def request_for(h,action,data,key=KEY,nonce=None,when=None):
    raw=json.dumps(data).encode();path='/internal/social-admin/v1/google/'+action
    timestamp=str(int(h.clock()) if when is None else when);nonce=nonce or secrets.token_hex(16)
    headers={'Content-Type':'application/json','X-GuDuu-Social-Time':timestamp,'X-GuDuu-Social-Nonce':nonce,
             'X-GuDuu-Social-Signature':signature(key,ISSUER,path,timestamp,nonce,raw)}
    return path,raw,headers

def send(platform,action,data,**kw):
    (h,_,_),client=platform;path,raw,headers=request_for(h,action,data,**kw)
    return client.post(path,data=raw,headers=headers,base_url=ISSUER)

def test_auth_replay_origin_cookie_and_disabled(platform):
    env,client=platform;h,_,_=env
    data={'actor':'admin-one'};nonce=secrets.token_hex(16)
    assert send(platform,'read',data,key=b'x'*32).status_code==403
    assert send(platform,'read',data,when=int(h.clock())-31).status_code==403
    assert send(platform,'read',data,nonce=nonce).status_code==200
    assert send(platform,'read',data,nonce=nonce).status_code==409
    for name,value in [('Origin','https://console.example'),('Cookie','session=x')]:
        path,raw,headers=request_for(h,'read',data);headers[name]=value
        assert client.post(path,data=raw,headers=headers,base_url=ISSUER).status_code==403
    assert client.post('/internal/social-admin/v1/google/read',json=data,base_url=ISSUER).status_code==403

def test_save_test_enable_without_operator_or_account_link(platform):
    env,client=platform;h,social,_=env
    fields={'client_id':'test.client','secret':'private-test-secret-000','team_id':'','key_id':''}
    saved=send(platform,'save',{'actor':'admin-one','version':0,'fields':fields})
    assert saved.status_code==200 and saved.json['version']==1
    assert 'private-test-secret' not in saved.text
    assert send(platform,'enable',{'actor':'admin-one','version':1}).status_code==409
    assert send(platform,'save',{'actor':'admin-one','version':0,'fields':fields}).status_code==409
    ticket=send(platform,'test',{'actor':'admin-one','version':1}).json['url']
    response=h.get(ticket)
    assert response.status_code==303
    assert h.get(ticket).status_code==400
    state=parse_qs(urlsplit(response.location).query)['state'][0]
    completed=finish(h,state)
    assert completed.status_code==303 and completed.location==RETURN
    assert social.config('google')['tested']
    with social.engine.connect() as conn: assert conn.execute(select(links)).first() is None
    assert send(platform,'enable',{'actor':'admin-one','version':1}).json['enabled']
    assert send(platform,'disable',{'actor':'admin-one','version':2}).json['enabled'] is False

def test_invalid_fields_and_ticket_browser_binding(platform):
    env,_=platform;h,social,_=env;config(env)
    assert send(platform,'save',{'actor':'admin','version':1,'fields':{}}).status_code==400
    ticket=send(platform,'test',{'actor':'admin','version':1}).json['url']
    h.clock.advance(91)
    assert h.get(ticket).status_code==400
    assert not social.config('google')['tested']
