# SPDX-FileCopyrightText: 2026 GUDUUOS INC.
# SPDX-License-Identifier: AGPL-3.0-only
import copy
from contextlib import contextmanager
from urllib.parse import urlsplit,parse_qs
import pytest
from guduu_personal.connectors import dropbox_connection as n

CFG={'enabled':True,'client_id':'fixtureclientid','client_secret':'fixture-secret','redirect_uri':'https://app.guduu.co'+n.CALLBACK}
class Rejected(Exception):
    def __init__(self,code,status=400):self.code=code;self.status=status
class App:
    Rejected=Rejected
    def __init__(self):self.rows={};self.actor='a'
    @contextmanager
    def database(self):yield self
    def account(self,c,actor):return copy.deepcopy(self.rows.get(actor,{}))
    def save(self,c,actor,value):self.rows[actor]=copy.deepcopy(value)
    def identify(self):return self.actor
@pytest.fixture
def app(monkeypatch):
    monkeypatch.setattr(n,'config',lambda:CFG)
    return App()
def run(a,action,**kw):return n.handle(a,a.actor,dict(action='dropbox_'+action,revision='',**kw))
def pair():return {'access_token':'access-fixture','refresh_token':'refresh-fixture','account_id':'fixture-account','scope':n.SCOPE,'email':'fixture@example.test','expires_in':3600}
def connect(a,monkeypatch):
    monkeypatch.setattr(n,'call',lambda *a,**kw:pair())
    s=run(a,'start',consent=True)
    return run(a,'finish',state=s['state'],code='code')
def test_state_and_secret_projection(app,monkeypatch):
    s=run(app,'start',consent=True);q=parse_qs(urlsplit(s['authorization_url']).query)
    assert q['code_challenge_method']==['S256'] and q['token_access_type']==['offline'] and len(q['state'][0])==43 and 'secret' not in str(s)
    app.actor='b'
    with pytest.raises(Rejected):run(app,'finish',state=s['state'],code='code')
    app.actor='a';monkeypatch.setattr(n,'call',lambda *a,**kw:pair())
    result=run(app,'finish',state=s['state'],code='code');assert result['dropbox']['readable']
    assert 'token' not in str(result)
    with pytest.raises(Rejected):run(app,'finish',state=s['state'],code='code')
def test_disabled_and_consent(app,monkeypatch):
    with pytest.raises(Rejected):run(app,'start',consent=False)
    monkeypatch.setattr(n,'config',lambda:None)
    assert not run(app,'status')['dropbox']['configured']
    with pytest.raises(Rejected):run(app,'start',consent=True)
def test_disconnect_during_exchange(app,monkeypatch):
    s=run(app,'start',consent=True)
    def call(*a,**kw):run(app,'disconnect');return pair()
    monkeypatch.setattr(n,'call',call)
    with pytest.raises(Rejected):run(app,'finish',state=s['state'],code='code')
    assert not run(app,'status')['dropbox']['readable']
def test_disconnect_during_read(app,monkeypatch):
    connect(app,monkeypatch)
    def call(*a,**kw):run(app,'disconnect');return {'entries':[]}
    monkeypatch.setattr(n,'call',call)
    with pytest.raises(Rejected):run(app,'list',path='',cursor='')
def test_recent_refresh_lock_is_busy_and_stale_lock_is_recovered(app,monkeypatch):
    connect(app,monkeypatch);g=app.rows['a']['dropbox_connection'];g['expires']=0;g['refreshing']=n.time.time()
    monkeypatch.setattr(n,'call',lambda *a,**kw:pytest.fail('must not refresh concurrently'))
    with pytest.raises(n.Unavailable,match='DROPBOX_REFRESH_BUSY'):n.access(app,'a')
    assert run(app,'status')['dropbox']['status']=='connected'
    app.rows['a']['dropbox_connection']['refreshing']=n.time.time()-120
    monkeypatch.setattr(n,'call',lambda *a,**kw:pair())
    assert n.access(app,'a')[0]=='access-fixture'
    assert 'refreshing' not in app.rows['a']['dropbox_connection']
@pytest.mark.parametrize('code,status',[('DROPBOX_UNAVAILABLE','connected'),('DROPBOX_REQUEST_FAILED','connected'),('DROPBOX_AUTH_REJECTED','reauth')])
def test_only_rejected_grant_requires_reauth(app,monkeypatch,code,status):
    connect(app,monkeypatch);app.rows['a']['dropbox_connection']['expires']=0
    def fail(*a,**kw):raise n.Unavailable(code)
    monkeypatch.setattr(n,'call',fail)
    with pytest.raises(n.Unavailable):n.access(app,'a')
    assert run(app,'status')['dropbox']['status']==status
    assert 'refreshing' not in app.rows['a']['dropbox_connection']
def test_refresh_rotation(app,monkeypatch):
    connect(app,monkeypatch);app.rows['a']['dropbox_connection']['expires']=0
    def call(method,url,**kw):
        return pair() if url.endswith('/token') else {'entries':[],'has_more':False}
    monkeypatch.setattr(n,'call',call)
    assert run(app,'list',path='',cursor='')['dropbox_result']['status']=='ready'
def test_bounds_and_callback(app,monkeypatch):
    connect(app,monkeypatch)
    with pytest.raises(Rejected):run(app,'list',path='a'*2001,cursor='')
    with pytest.raises(Rejected):run(app,'list',path='https://evil.test',cursor='')
    assert n.callback({'state':'a'*43,'code':'abc'}).startswith(n.RETURN+'?')
    with pytest.raises(ValueError):n.callback({'state':'bad','code':'abc'})

def test_endpoint_allowlist():
    with pytest.raises(n.Unavailable):n.call('GET','https://evil.test')

def test_each_user_reads_and_disconnects_only_own_grant(app,monkeypatch):
    connect(app,monkeypatch)
    app.rows['a']['dropbox_connection']['access_token']='user-a-token'
    app.actor='b'
    assert not run(app,'status')['dropbox']['readable']
    with pytest.raises(n.Unavailable):run(app,'list',path='',cursor='')
    connect(app,monkeypatch)
    app.rows['b']['dropbox_connection']['access_token']='user-b-token'
    seen=[]
    def read_call(method,url,**kw):
        seen.append(kw['token']);return {'entries':[],'has_more':False}
    monkeypatch.setattr(n,'call',read_call)
    run(app,'list',path='',cursor='');app.actor='a';run(app,'list',path='',cursor='')
    assert seen==['user-b-token','user-a-token']
    run(app,'disconnect');app.actor='b'
    assert run(app,'status')['dropbox']['readable']
    run(app,'list',path='',cursor='');assert seen[-1]=='user-b-token'


def test_refresh_preserves_long_lived_refresh_token():
    result=n.credentials({'access_token':'new-access-fixture','expires_in':14400},{'refresh_token':'old-refresh-fixture'})
    assert result['refresh_token']=='old-refresh-fixture'

def test_missing_scope_rejected(app,monkeypatch):
    s=run(app,'start',consent=True)
    monkeypatch.setattr(n,'call',lambda *a,**kw:{**pair(),'scope':'account_info.read'})
    with pytest.raises(Rejected):run(app,'finish',state=s['state'],code='code')
    assert not run(app,'status')['dropbox']['readable']

def test_folder_pagination_and_pkce(app,monkeypatch):
    s=run(app,'start',consent=True); verifier=app.rows['a']['dropbox_pending']['verifier']
    q=parse_qs(urlsplit(s['authorization_url']).query)
    assert q['code_challenge']==[n.base64.urlsafe_b64encode(n.hashlib.sha256(verifier.encode()).digest()).decode().rstrip('=')]
    seen=[]
    def call(method,url,**kw):
        seen.append((url,kw));return pair()
    monkeypatch.setattr(n,'call',call)
    run(app,'finish',state=s['state'],code='code')
    assert seen[0][1]['data']['code_verifier']==verifier
    def page(method,url,**kw):
        assert url.endswith('/list_folder/continue') and kw['data']=={'cursor':'fixture-cursor'}
        return {'entries':[{'.tag':'folder','id':'id:fixture','name':'Folder','path_lower':'/folder'}],'has_more':False}
    monkeypatch.setattr(n,'call',page)
    result=run(app,'list',path='',cursor='fixture-cursor')['dropbox_result']
    assert result['items'][0]['folder'] and result['cursor']==''


def test_write_scope_requires_separate_consent_and_verified_grant(app,monkeypatch):
    connect(app,monkeypatch)
    assert not run(app,'status')['dropbox']['writeable']
    with pytest.raises(Rejected):run(app,'write_start',consent=False)
    start=run(app,'write_start',consent=True)
    query=parse_qs(urlsplit(start['authorization_url']).query)
    assert 'files.content.write' in query['scope'][0].split()
    monkeypatch.setattr(n,'call',lambda *a,**kw:pair())
    with pytest.raises(Rejected):run(app,'finish',state=start['state'],code='code')
    assert not run(app,'status')['dropbox']['writeable']
    start=run(app,'write_start',consent=True)
    monkeypatch.setattr(n,'call',lambda *a,**kw:{**pair(),'scope':n.WRITE_SCOPE})
    run(app,'finish',state=start['state'],code='code')
    assert run(app,'status')['dropbox']['writeable']
    run(app,'disconnect')
    assert not run(app,'status')['dropbox']['writeable']
@pytest.mark.parametrize('status,code',[(400,'DROPBOX_AUTH_REJECTED'),(401,'DROPBOX_AUTH_REJECTED'),(429,'DROPBOX_REQUEST_FAILED'),(500,'DROPBOX_REQUEST_FAILED')])
def test_token_endpoint_status_classification(app,monkeypatch,status,code):
    class Response:
        status_code=status
        def iter_bytes(self):return iter([b'{"error":"invalid_grant"}'])
    class Client:
        def __init__(self,**kw):pass
        def __enter__(self):return self
        def __exit__(self,*a):return False
        @contextmanager
        def stream(self,*a,**kw):yield Response()
    monkeypatch.setattr(n.httpx,'Client',Client)
    with pytest.raises(n.Unavailable,match=code):n.call('POST',n.TOKEN_URL,data={'grant_type':'refresh_token'})
