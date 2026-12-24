# SPDX-FileCopyrightText: 2026 GUDUUOS INC.
# SPDX-License-Identifier: AGPL-3.0-only
"""No-network exact-target and no-overwrite document write acceptance."""
import copy,json,sqlite3
from contextlib import contextmanager
from types import SimpleNamespace
import pytest
from guduu_personal.connectors import document_writes as w
from guduu_personal.connectors import connector_write_journal as journal
from test_connector_write_journal import Rejected
PAGE='11111111-1111-4111-8111-111111111111'
BLOCK='22222222-2222-4222-8222-222222222222'

@pytest.fixture(params=['notion','dropbox'])
def service(request,monkeypatch):
    provider=request.param;adapter=w.NotionAppend if provider=='notion' else w.DropboxCreate
    db=sqlite3.connect(':memory:');db.row_factory=sqlite3.Row;journal.install(db)
    a={'enabled':True,'binding':'binding','dropbox_connection':{'scopes':'files.content.write'}}
    @contextmanager
    def database():
        with db:yield db
    app=SimpleNamespace(database=database,identify=lambda:'one',Rejected=Rejected,account=lambda c,x:a,seal=lambda x,k,v:json.dumps(v),unseal=lambda x,k,v:json.loads(v))
    monkeypatch.setattr(w.notion,'binding',lambda a:a['binding']);monkeypatch.setattr(w.dropbox,'binding',lambda a:a['binding'])
    monkeypatch.setattr(w,'credentials',lambda *args:('token',a['binding'],'identity'))
    payload={'page':PAGE,'text':'Exact text'} if provider=='notion' else {'path':'/file.md','text':'Exact text'}
    state={'writes':0,'lost':False,'result':None,'exists':False,'changed':False}
    def call(method,url,token,**kw):
        if '/pages/' in url:return {'object':'page','id':PAGE,'properties':{'title':{'type':'title','title':[{'plain_text':'Target'}]}}}
        if method=='PATCH':
            state['writes']+=1
            assert kw['data']=={'children':[{'object':'block','type':'paragraph','paragraph':{'rich_text':[{'type':'text','text':{'content':'Exact text'}}]}}]}
            state['result']={'id':BLOCK,'type':'paragraph','parent':{'page_id':PAGE},'paragraph':{'rich_text':[{'plain_text':'Exact text'}]}}
            if state['lost']:raise TimeoutError()
            return {'results':[copy.deepcopy(state['result'])]}
        if '/blocks/' in url:return copy.deepcopy(state['result'])
        if url.endswith('/upload'):
            state['writes']+=1
            assert kw['content']==b'Exact text'
            assert kw['argument']['mode']=='add' and kw['argument']['strict_conflict'] is True and kw['argument']['autorename'] is False
            state['result']={'.tag':'file','id':'id:original','rev':'abc','path_lower':'/file.md','size':10,'content_hash':w.DropboxCreate.content_hash('Exact text')}
            if state['lost']:raise TimeoutError()
            return copy.deepcopy(state['result'])
        if url.endswith('/get_metadata'):
            if kw['data']['path'].startswith('id:'):return copy.deepcopy(state['result'])
            if state['exists']:return {'.tag':'file','id':'id:existing'}
            raise w.Missing()
        raise AssertionError((method,url))
    monkeypatch.setattr(w,'request',call)
    yield app,a,state,adapter,payload
    db.close()


def test_confirm_once_and_exact_readback(service):
    app,_,s,adapter,payload=service
    p=journal.prepare(app,'one','a'*32,adapter.OPERATION,payload,adapter)
    assert s['writes']==0
    result=journal.confirm(app,'one','a'*32,p['digest'],True,adapter)
    assert result['state']=='verified'
    assert journal.confirm(app,'one','a'*32,p['digest'],True,adapter)['state']=='verified'
    assert s['writes']==1


def test_lost_response_never_replays_or_guesses_resource(service):
    app,_,s,adapter,payload=service;p=journal.prepare(app,'one','a'*32,adapter.OPERATION,payload,adapter);s['lost']=True
    assert journal.confirm(app,'one','a'*32,p['digest'],True,adapter)['state']=='uncertain'
    assert journal.recover(app,'one','a'*32,adapter)['state']=='uncertain'
    assert journal.confirm(app,'one','a'*32,p['digest'],True,adapter)['state']=='uncertain'
    assert s['writes']==1


def test_changed_binding_cannot_dispatch(service):
    app,a,s,adapter,payload=service;p=journal.prepare(app,'one','a'*32,adapter.OPERATION,payload,adapter);a['binding']='changed'
    with pytest.raises(Rejected):journal.confirm(app,'one','a'*32,p['digest'],True,adapter)
    assert s['writes']==0


def test_changed_readback_cannot_verify(service,monkeypatch):
    app,_,s,adapter,payload=service;p=journal.prepare(app,'one','a'*32,adapter.OPERATION,payload,adapter)
    read=adapter.readback;monkeypatch.setattr(adapter,'readback',lambda *a:None)
    assert journal.confirm(app,'one','a'*32,p['digest'],True,adapter)['state']=='uncertain'
    if adapter is w.NotionAppend:s['result']['parent']['page_id']='33333333-3333-4333-8333-333333333333'
    else:s['result']['rev']='different'
    monkeypatch.setattr(adapter,'readback',read)
    assert journal.recover(app,'one','a'*32,adapter)['state']=='uncertain'
    assert s['writes']==1


def test_dropbox_existing_file_never_overwritten(service):
    app,_,s,adapter,payload=service
    if adapter is not w.DropboxCreate:return
    s['exists']=True
    with pytest.raises(w.Unavailable):journal.prepare(app,'one','a'*32,adapter.OPERATION,payload,adapter)
    assert s['writes']==0

@pytest.mark.parametrize('path',['/../file.md','/folder/./file.md','/file.exe','//file.md','/file.md/','/a\\b.md'])
def test_dropbox_path_boundaries(path):
    with pytest.raises(ValueError):w.DropboxCreate.validate({'path':path,'text':'Content'})

@pytest.mark.parametrize('status,body,missing',[(403,{'error':{}},False),(429,{},False),(409,{'error':{'.tag':'path','path':{'.tag':'not_found'}}},True),(409,{'error':{'.tag':'path','path':{'.tag':'no_permission'}}},False)])
def test_transport_distinguishes_absence_from_permission_failure(monkeypatch,status,body,missing):
    import httpx
    original=httpx.Client;seen=[]
    def handler(request):
        seen.append(request)
        return httpx.Response(status,json=body)
    monkeypatch.setattr(w.httpx,'Client',lambda **kw:original(transport=httpx.MockTransport(handler),**kw))
    with pytest.raises(w.Unavailable) as raised:w.request('POST','https://api.dropboxapi.com/2/files/get_metadata','fixture-token',data={'path':'/file.md'})
    assert isinstance(raised.value,w.Missing)==missing
    assert len(seen)==1

def test_transport_rejects_arbitrary_endpoints_before_token_disclosure(monkeypatch):
    def forbidden(**kwargs):raise AssertionError('Must not create HTTP client')
    monkeypatch.setattr(w.httpx,'Client',forbidden)
    for method,url in [('GET','https://evil.test'),('DELETE','https://api.notion.com/v1/blocks/'+BLOCK),('POST','https://content.dropboxapi.com/2/files/delete_v2')]:
        with pytest.raises(w.Unavailable):w.request(method,url,'fixture-token')
