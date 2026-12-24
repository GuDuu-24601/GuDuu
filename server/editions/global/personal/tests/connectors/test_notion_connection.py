# SPDX-FileCopyrightText: 2026 GUDUUOS INC.
# SPDX-License-Identifier: AGPL-3.0-only
import copy
from contextlib import contextmanager
from urllib.parse import urlsplit,parse_qs
import pytest
from guduu_personal.connectors import notion_connection as n

CFG={'enabled':True,'client_id':'428d872b-594c-81b1-97aa-003797d4431c','client_secret':'fixture-secret','redirect_uri':'https://app.guduu.co'+n.CALLBACK}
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
def run(a,action,**kw):return n.handle(a,a.actor,dict(action='notion_'+action,revision='',**kw))
def pair():return {'access_token':'access-fixture','refresh_token':'refresh-fixture','workspace_id':'workspace','workspace_name':'Test','expires_in':3600}
def connect(a,monkeypatch):
    monkeypatch.setattr(n,'call',lambda *a,**kw:pair())
    s=run(a,'start',consent=True)
    return run(a,'finish',state=s['state'],code='code')
def test_state_and_secret_projection(app,monkeypatch):
    s=run(app,'start',consent=True);q=parse_qs(urlsplit(s['authorization_url']).query)
    assert q['owner']==['user'] and len(q['state'][0])==43 and 'secret' not in str(s)
    app.actor='b'
    with pytest.raises(Rejected):run(app,'finish',state=s['state'],code='code')
    app.actor='a';monkeypatch.setattr(n,'call',lambda *a,**kw:pair())
    result=run(app,'finish',state=s['state'],code='code');assert result['notion']['readable']
    assert 'token' not in str(result)
    with pytest.raises(Rejected):run(app,'finish',state=s['state'],code='code')
def test_disabled_and_consent(app,monkeypatch):
    with pytest.raises(Rejected):run(app,'start',consent=False)
    monkeypatch.setattr(n,'config',lambda:None)
    assert not run(app,'status')['notion']['configured']
    with pytest.raises(Rejected):run(app,'start',consent=True)
def test_disconnect_during_exchange(app,monkeypatch):
    s=run(app,'start',consent=True)
    def call(*a,**kw):run(app,'disconnect');return pair()
    monkeypatch.setattr(n,'call',call)
    with pytest.raises(Rejected):run(app,'finish',state=s['state'],code='code')
    assert not run(app,'status')['notion']['readable']
def test_disconnect_during_read(app,monkeypatch):
    connect(app,monkeypatch)
    def call(*a,**kw):run(app,'disconnect');return {'results':[]}
    monkeypatch.setattr(n,'call',call)
    with pytest.raises(Rejected):run(app,'search',query='')
def test_refresh_uncertain_never_replayed(app,monkeypatch):
    connect(app,monkeypatch);g=app.rows['a']['notion_connection'];g['expires']=0;g['refreshing']=n.time.time()-120
    def fail(*a,**kw):raise AssertionError('must not replay')
    monkeypatch.setattr(n,'call',fail)
    with pytest.raises(n.Unavailable):run(app,'search',query='')
    assert run(app,'status')['notion']['status']=='reauth'
def test_refresh_rotation(app,monkeypatch):
    connect(app,monkeypatch);app.rows['a']['notion_connection']['expires']=0
    def call(method,url,**kw):
        return pair() if url.endswith('/token') else {'results':[],'has_more':False}
    monkeypatch.setattr(n,'call',call)
    assert run(app,'search',query='')['notion_result']['status']=='ready'
def test_bounds_and_callback(app,monkeypatch):
    connect(app,monkeypatch)
    with pytest.raises(Rejected):run(app,'search',query='a'*201)
    with pytest.raises(Rejected):run(app,'page',page_id='https://evil.test')
    assert n.callback({'state':'a'*43,'code':'abc'}).startswith(n.RETURN+'?')
    with pytest.raises(ValueError):n.callback({'state':'bad','code':'abc'})

def test_endpoint_allowlist():
    with pytest.raises(n.Unavailable):n.call('GET','https://evil.test')

def test_each_user_reads_and_disconnects_only_own_grant(app,monkeypatch):
    connect(app,monkeypatch)
    app.rows['a']['notion_connection']['access_token']='user-a-token'
    app.actor='b'
    assert not run(app,'status')['notion']['readable']
    with pytest.raises(n.Unavailable):run(app,'search',query='')
    connect(app,monkeypatch)
    app.rows['b']['notion_connection']['access_token']='user-b-token'
    seen=[]
    def read_call(method,url,**kw):
        seen.append(kw['token']);return {'results':[],'has_more':False}
    monkeypatch.setattr(n,'call',read_call)
    run(app,'search',query='');app.actor='a';run(app,'search',query='')
    assert seen==['user-b-token','user-a-token']
    run(app,'disconnect');app.actor='b'
    assert run(app,'status')['notion']['readable']
    run(app,'search',query='');assert seen[-1]=='user-b-token'

def test_stale_refresh_projects_reauth_and_allows_new_callback_without_old_refresh(app,monkeypatch):
    connect(app,monkeypatch)
    g=app.rows['a']['notion_connection']
    g.update(expires=0,refreshing=n.time.time()-120)
    def unexpected(*args,**kwargs):raise AssertionError('old refresh dispatched')
    monkeypatch.setattr(n,'call',unexpected)
    assert run(app,'status')['notion']['status']=='reauth'
    assert 'authorization_url' in run(app,'start',consent=True)
    assert g['refresh_token']

def test_notion_claimed_exchange_matches_once_and_strips_cookies():
    from guduu_personal.privacy import privacy_http
    from guduu_personal.privacy import privacy_oauth
    cfg={'client_id':'test','client_secret':'secret','redirect_uri':'https://app.guduu.co/personal-ai/notion/callback'}
    import base64
    headers={'authorization':'Basic '+base64.b64encode(b'test:secret').decode(),'notion-version':'2026-03-11','Cookie':'discard'}
    def call(method,url,data):
        req=privacy_http.Request(method,url,headers=headers,json=data)
        safe=privacy_oauth.protected_request(req)
        assert 'cookie' not in safe.headers and safe.content==req.content
        assert privacy_oauth.protected_request(req) is None
        return 'ok'
    assert privacy_oauth.notion_exchange(call,cfg,'test-code')=='ok'
    def changed(method,url,data):
        req=privacy_http.Request(method,url,headers=headers,json=dict(data,code='changed'))
        with pytest.raises(RuntimeError):privacy_oauth.protected_request(req)
        assert privacy_oauth.protected_request(req) is None
    privacy_oauth.notion_exchange(changed,cfg,'test-code')
