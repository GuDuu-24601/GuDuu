# SPDX-FileCopyrightText: 2026 GUDUUOS INC.
# SPDX-License-Identifier: AGPL-3.0-only
import hashlib
import json
import sqlite3
from contextlib import contextmanager
from types import SimpleNamespace
import pytest
from guduu_personal.connectors import google_workspace as w
from guduu_personal.connectors import connector_write_journal as journal
from test_idea_board import Rejected

@pytest.fixture(params=list(w.ADAPTERS.values()))
def service(request,monkeypatch):
    adapter=request.param;db=sqlite3.connect(':memory:');db.row_factory=sqlite3.Row;journal.install(db)
    @contextmanager
    def database(**kwargs):
        with db:yield db
    account={'enabled':True,'google_connection':{'generation':'g1','subject':'subject','scopes':list(w.google.SERVICE_SCOPES)}}
    app=SimpleNamespace(database=database,account=lambda c,a:account,identify=lambda:'owner',Rejected=Rejected,
                        seal=lambda a,k,v:json.dumps(v),unseal=lambda a,k,v:json.loads(v))
    monkeypatch.setattr(w.google,'binding',lambda a:a['google_connection']['generation'])
    monkeypatch.setattr(w.google,'access',lambda app,actor:('token',account['google_connection']['generation']))
    calendar=adapter.OPERATION.startswith('calendar')
    payload={'calendar':'primary','text':'Exact description'} if calendar else {'text':'Exact content'}
    if calendar:
        if adapter.MODE!='create':payload['event']='abcde12345'
        if adapter.MODE!='delete':payload.update(title='Review',start='2026-12-04T10:00:00-08:00',end='2026-12-04T11:00:00-08:00',timezone='America/Los_Angeles')
    elif adapter.MODE=='create':payload.update(parent='root',name='report.txt')
    else:payload['file']='file1'
    state={'writes':0,'lost':False,'etag':'"v1"','remote':None,'headers':None}
    def call(method,url,token,**kw):
        if '/calendarList/' in url:return {'id':'primary','summary':'My calendar','accessRole':'owner','timeZone':'America/Los_Angeles'}
        if url.endswith('/generateIds'):return {'ids':['newfile1']}
        if method!='GET':
            state['writes']+=1;state['headers']=kw.get('headers',{})
            if calendar:
                ident=url.rsplit('/',1)[-1] if adapter.MODE!='create' else kw['data']['id']
                state['remote']={'id':ident,'etag':'"v2"','status':'cancelled' if adapter.MODE=='delete' else 'confirmed',**(kw.get('data') or {})}
            else:
                state['remote']={'id':'newfile1' if adapter.MODE=='create' else 'file1','name':'report.txt','mimeType':'text/plain','parents':['folder1'],'version':'2','_etag':'"v2"','trashed':adapter.MODE=='trash','size':str(len(payload['text'].encode())),'md5Checksum':hashlib.md5(payload['text'].encode()).hexdigest(),'capabilities':{'canEdit':True}}
            if state['lost']:raise TimeoutError()
            return state['remote']
        if state['remote'] and url.endswith('/'+state['remote']['id']):return state['remote']
        if calendar:return {'id':'abcde12345','etag':state['etag'],'summary':'Old','description':'Old','start':{'dateTime':'2026-12-04T09:00:00-08:00'},'end':{'dateTime':'2026-12-04T10:00:00-08:00'}}
        return {'id':'folder1' if adapter.MODE=='create' else 'file1','name':'report.txt','mimeType':'application/vnd.google-apps.folder' if adapter.MODE=='create' else 'text/plain','version':'1','_etag':state['etag'],'capabilities':{'canAddChildren':True,'canEdit':True}}
    monkeypatch.setattr(w,'request',call)
    yield app,account,adapter,payload,state
    db.close()


def test_confirm_and_exact_readback_once(service):
    app,_,a,p,s=service
    preview=journal.prepare(app,'owner','a'*32,a.OPERATION,p,a)
    assert s['writes']==0
    assert journal.confirm(app,'owner','a'*32,preview['digest'],True,a)['state']=='verified'
    assert journal.confirm(app,'owner','a'*32,preview['digest'],True,a)['state']=='verified'
    assert s['writes']==1
    if a.MODE in ('update','delete','trash'):assert s['headers']['If-Match']=='"v1"'


def test_lost_write_recovers_by_known_identity_without_resend(service):
    app,_,a,p,s=service;preview=journal.prepare(app,'owner','a'*32,a.OPERATION,p,a);s['lost']=True
    assert journal.confirm(app,'owner','a'*32,preview['digest'],True,a)['state']=='uncertain'
    assert journal.recover(app,'owner','a'*32,a)['state']=='verified'
    assert s['writes']==1


def test_scope_revocation_blocks_confirm(service):
    app,account,a,p,s=service;preview=journal.prepare(app,'owner','a'*32,a.OPERATION,p,a)
    account['google_connection']['scopes']=[]
    with pytest.raises(Rejected):journal.confirm(app,'owner','a'*32,preview['digest'],True,a)
    assert s['writes']==0


def test_version_or_target_change_requires_new_preview(service):
    app,_,a,p,s=service
    if a.MODE=='create':return
    preview=journal.prepare(app,'owner','a'*32,a.OPERATION,p,a);s['etag']='"changed"'
    with pytest.raises(Rejected):journal.confirm(app,'owner','a'*32,preview['digest'],True,a)
    assert s['writes']==0


def test_changed_content_never_verifies(service,monkeypatch):
    app,_,a,p,s=service;preview=journal.prepare(app,'owner','a'*32,a.OPERATION,p,a);s['lost']=True
    journal.confirm(app,'owner','a'*32,preview['digest'],True,a)
    s['remote']['id']='wrong'
    assert journal.recover(app,'owner','a'*32,a)['state']=='uncertain'
    assert s['writes']==1


def test_time_offset_must_match_timezone():
    with pytest.raises(ValueError):w.CalendarWrite.validate(dict(calendar='primary',text='Review',title='Test',start='2026-12-04T10:00:00+08:00',end='2026-12-04T11:00:00+08:00',timezone='America/Los_Angeles'))


def test_scopes_are_independent(monkeypatch):
    monkeypatch.setattr(w.google,'config',lambda:{'client_id':'client'})
    account={'google_connection':{'client':'client','refresh_token':'fixture','scopes':[w.google.GMAIL_SCOPE]}}
    assert not w.google.projection(account)['calendar_readable']
    assert not w.google.projection(account)['drive_writeable']
    account['google_connection']['scopes']=[w.google.CALENDAR_READ_SCOPE,w.google.DRIVE_READ_SCOPE]
    value=w.google.projection(account);assert value['calendar_readable'] and value['drive_readable'] and not value['calendar_writeable'] and not value['drive_writeable']


@pytest.mark.parametrize('code',[301,401,403,404,412,429,500])
def test_http_transport_fails_closed_without_redirect_or_retry(monkeypatch,code):
    import httpx
    original=httpx.Client;calls=[]
    def handler(request):calls.append(request);return httpx.Response(code,headers={'location':'https://evil.invalid'},json={})
    def client(**kwargs):
        assert kwargs['follow_redirects'] is False and kwargs['trust_env'] is False
        return original(transport=httpx.MockTransport(handler),**kwargs)
    monkeypatch.setattr(w.httpx,'Client',client)
    with pytest.raises(w.Unavailable):w.request('PATCH',w.DRIVE+'files/file1','synthetic',data={'trashed':True})
    assert len(calls)==1


def test_http_multipart_and_conditional_headers_are_preserved(monkeypatch):
    import httpx
    original=httpx.Client;calls=[]
    def handler(request):
        calls.append(request);return httpx.Response(200,headers={'ETag':'"2"'},json={'id':'file1'})
    monkeypatch.setattr(w.httpx,'Client',lambda **kw:original(transport=httpx.MockTransport(handler),**kw))
    result=w.request('PATCH',w.UPLOAD+'files/file1','synthetic',params={'uploadType':'media'},content=b'Exact content',headers={'If-Match':'"1"','Content-Type':'text/plain'})
    assert result['_etag']=='"2"' and calls[0].content==b'Exact content'
    assert calls[0].headers['If-Match']=='"1"' and calls[0].url.params['uploadType']=='media'
    with pytest.raises(w.Unavailable):w.request('POST','https://evil.invalid/files','synthetic')
    assert len(calls)==1

@pytest.mark.parametrize('mode',['normal','oversized','changed'])
def test_drive_content_has_own_bound_and_version_readback(monkeypatch,mode):
    monkeypatch.setattr(w,'credentials',lambda *a,**kw:('token','bound','subject'))
    reads=[]
    def transport(method,url,token,**kw):
        if kw.get('media'):return 'x'*(64001 if mode=='oversized' else 10)
        reads.append(url)
        return {'id':'file1','name':'fixture.txt','mimeType':'text/plain','size':'10','version':'2' if mode=='changed' and len(reads)>1 else '1'}
    monkeypatch.setattr(w,'request',transport)
    if mode=='normal':assert w.read(None,'owner','drive','file1')['items'][0]['text']=='x'*10
    else:
        with pytest.raises(w.Unavailable):w.read(None,'owner','drive','file1')

from test_google_connection import app,connect,run
@pytest.mark.parametrize('action',['calendar_start','calendar_write_start','drive_start','drive_write_start'])
def test_workspace_incremental_authorization_keeps_existing_grant_until_callback(app,monkeypatch,action):
    from urllib.parse import parse_qs,urlsplit
    import copy
    connect(app,monkeypatch);before=copy.deepcopy(app.rows['a']['google_connection'])
    value=run(app,action,consent=True)
    scope=parse_qs(urlsplit(value['authorization_url']).query)['scope'][0]
    assert scope=='openid email '+w.google.START_SCOPES['google_'+action]
    assert app.rows['a']['google_connection']==before
