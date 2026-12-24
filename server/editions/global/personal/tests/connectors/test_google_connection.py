# SPDX-FileCopyrightText: 2026 GUDUUOS INC.
# SPDX-License-Identifier: AGPL-3.0-only
import copy
import sqlite3
from contextlib import contextmanager
from urllib.parse import urlsplit,parse_qs
import pytest
from guduu_personal.connectors import google_connection as g

CFG={'client_id':'123-fixture.apps.googleusercontent.com','client_secret':'fixture-secret','redirect_uri':'https://app.guduu.co'+g.CALLBACK}
class Rejected(Exception):
    def __init__(self,code,status=400):self.code=code;self.status=status
class App:
    Rejected=Rejected
    def __init__(self):self.rows={};self.actor='a';self.db=sqlite3.connect(':memory:')
    @contextmanager
    def database(self):yield self
    def execute(self,*args):return self.db.execute(*args)
    def account(self,c,actor):return copy.deepcopy(self.rows.get(actor,{}))
    def save(self,c,actor,value):self.rows[actor]=copy.deepcopy(value)
    def identify(self):return self.actor
@pytest.fixture
def app(monkeypatch):
    monkeypatch.setattr(g,'config',lambda:CFG)
    return App()
def run(a,action,**kw):return g.handle(a,a.actor,dict(action='google_'+action,revision='',**kw))
def start(a):return run(a,'start',consent=True)
def provider(monkeypatch):
    calls=[]
    def call(method,url,**kw):
        calls.append((url,kw))
        if url.endswith('/token'):return {'access_token':'access-fixture','refresh_token':'refresh-fixture','expires_in':3600,'scope':'openid email '+g.SCOPE}
        if url.endswith('/userinfo'):return {'sub':'subject','email':'test@example.invalid','email_verified':True}
        raise AssertionError(url)
    monkeypatch.setattr(g,'call',call);return calls
def connect(a,monkeypatch):
    provider(monkeypatch);s=start(a);return run(a,'finish',state=s['state'],code='code')
def test_pkce_minimal_scopes_and_state(app):
    s=start(app);q=parse_qs(urlsplit(s['authorization_url']).query)
    assert q['code_challenge_method']==['S256'] and len(q['code_challenge'][0])==43
    assert q['scope']==['openid email '+g.SCOPE] and q['access_type']==['offline']
    assert 'verifier' not in str(s) and 'secret' not in str(s)
def test_consent_and_no_config(app,monkeypatch):
    with pytest.raises(Rejected):run(app,'start',consent=False)
    monkeypatch.setattr(g,'config',lambda:None)
    assert not run(app,'status')['google']['configured']
    with pytest.raises(Rejected):start(app)
def test_account_isolation(app,monkeypatch):
    s=start(app);provider(monkeypatch);app.actor='b'
    with pytest.raises(Rejected):run(app,'finish',state=s['state'],code='code')
    assert not run(app,'status')['google']['youtube_readable']
def test_single_claim_replay_and_projection(app,monkeypatch):
    s=start(app);calls=provider(monkeypatch);res=run(app,'finish',state=s['state'],code='code')
    assert res['google']['youtube_readable'] and 'token' not in str(res)
    with pytest.raises(Rejected):run(app,'finish',state=s['state'],code='code')
    assert len(calls)==2
    assert start(app)['already_connected']
def test_expired_and_replaced_state(app):
    s=start(app);start(app)
    with pytest.raises(Rejected):run(app,'finish',state=s['state'],code='code')
    p=app.rows['a']['google_pending'];p['expires']=0
    with pytest.raises(Rejected):run(app,'finish',state=p['state'],code='code')
def test_disconnect_wins_over_late_exchange(app,monkeypatch):
    s=start(app)
    def call(method,url,**kw):
        if url.endswith('/token'):
            run(app,'disconnect')
            return {'access_token':'access-fixture','refresh_token':'refresh-fixture','expires_in':3600,'scope':g.SCOPE}
        return {'sub':'subject','email_verified':True}
    monkeypatch.setattr(g,'call',call)
    with pytest.raises(Rejected):run(app,'finish',state=s['state'],code='code')
    assert not run(app,'status')['google']['youtube_readable']
@pytest.mark.parametrize('change',[{'scope':'openid email'},{'expires_in':True},{'refresh_token':''},{'access_token':''}])
def test_partial_or_bad_credentials_rejected(change):
    v={'access_token':'access-fixture','refresh_token':'refresh-fixture','expires_in':3600,'scope':g.SCOPE};v.update(change)
    with pytest.raises(g.Unavailable):g.credentials(v)
def test_refresh_and_cached_reads_share_connection(app,monkeypatch):
    connect(app,monkeypatch);app.rows['a']['google_connection']['expires']=0
    calls=provider(monkeypatch);monkeypatch.setattr(g,'youtube',lambda token:{'items':[{'title':'owned'}],'subscriptions':[],'checked_at':g.time.time(),'status':'ready'})
    assert run(app,'youtube')['youtube']['items']==[{'title':'owned'}]
    assert 'owned' in g.context(app,'a','我的 YouTube 訂閱')
    assert len(calls)==1
    app.actor='b';assert run(app,'youtube')['youtube']['items']==[]
    app.actor='a';run(app,'disconnect');assert run(app,'youtube')['youtube']['items']==[]
def test_refresh_failure_requires_reauth(app,monkeypatch):
    connect(app,monkeypatch);app.rows['a']['google_connection']['expires']=0
    def fail(*a,**kw):raise g.Unavailable('GOOGLE_AUTH_REJECTED')
    monkeypatch.setattr(g,'call',fail)
    assert run(app,'youtube')['youtube']['status']=='unavailable'
    assert run(app,'status')['google']['status']=='reauth'
@pytest.mark.parametrize('code',['GOOGLE_UNAVAILABLE','GOOGLE_REQUEST_FAILED','RESPONSE_LIMIT','INVALID_EXPIRY'])
def test_transient_refresh_failure_stays_connected_and_retryable(app,monkeypatch,code):
    connect(app,monkeypatch);app.rows['a']['google_connection']['expires']=0
    def fail(*a,**kw):raise g.Unavailable(code)
    monkeypatch.setattr(g,'call',fail)
    with pytest.raises(g.Unavailable):g.access(app,'a')
    assert run(app,'status')['google']['status']=='connected'
    assert 'refreshing' not in app.rows['a']['google_connection']
    provider(monkeypatch)
    assert g.access(app,'a')[0]=='access-fixture'
def test_stale_refresh_lock_is_recovered(app,monkeypatch):
    connect(app,monkeypatch);app.rows['a']['google_connection'].update(expires=0,refreshing=g.time.time())
    with pytest.raises(g.Unavailable,match='GOOGLE_REFRESH_BUSY'):g.access(app,'a')
    assert run(app,'status')['google']['status']=='connected'
    app.rows['a']['google_connection']['refreshing']=g.time.time()-60
    provider(monkeypatch)
    assert g.access(app,'a')[0]=='access-fixture'
@pytest.mark.parametrize('status,code',[(400,'GOOGLE_AUTH_REJECTED'),(401,'GOOGLE_AUTH_REJECTED'),(429,'GOOGLE_REQUEST_FAILED'),(503,'GOOGLE_REQUEST_FAILED')])
def test_token_endpoint_status_classification(monkeypatch,status,code):
    class Response:
        status_code=status
        def iter_bytes(self):return iter([b'{"error":"invalid_grant"}'])
    class Client:
        def __init__(self,**kw):pass
        def __enter__(self):return self
        def __exit__(self,*a):return False
        @contextmanager
        def stream(self,*a,**kw):yield Response()
    monkeypatch.setattr(g.httpx,'Client',Client)
    with pytest.raises(g.Unavailable,match=code):g.call('POST',g.TOKEN_URL,data={})
def test_disconnect_during_read_does_not_return_data(app,monkeypatch):
    connect(app,monkeypatch)
    def fetch(token):run(app,'disconnect');return {'items':['private'],'checked_at':g.time.time()}
    monkeypatch.setattr(g,'youtube',fetch)
    assert run(app,'youtube')['youtube']['items']==[]
def test_callback_fixed_destination():
    state='a'*43
    assert g.callback({'state':state,'code':'abc'}).startswith(g.RETURN+'?')
    assert g.callback({'state':state,'code':'abc','redirect_uri':'https://evil.test'}) == g.callback({'state':state,'code':'abc'})
    with pytest.raises(ValueError):g.callback({'state':'bad','code':'abc'})
def test_video_shape_and_bounds(monkeypatch):
    channel='UC'+'a'*22;vid='b'*11
    def call(method,url,**kw):
        if url.endswith('/subscriptions'):return {'items':[{'snippet':{'title':'Channel','resourceId':{'channelId':channel}}}]}
        if url.endswith('/channels'):return {'items':[{'contentDetails':{'relatedPlaylists':{'uploads':'UU'+'a'*22}}}]}
        return {'items':[{'snippet':{'title':'<b>Video</b>','resourceId':{'videoId':vid},'publishedAt':'2026-11-29T00:00:00Z'}}]}
    monkeypatch.setattr(g,'call',call);r=g.youtube('fixture')
    assert r['items'][0]['kind']=='video' and r['items'][0]['title']=='Video'
    assert r['items'][0]['url']=='https://www.youtube.com/watch?v='+vid
    assert not r['partial']
def test_unknown_write_outcome_is_not_replayed(app,monkeypatch):
    s=start(app);calls=[]
    def fail(*args,**kw):calls.append(1);raise g.Unavailable()
    monkeypatch.setattr(g,'call',fail)
    for _ in range(2):
        with pytest.raises(Rejected):run(app,'finish',state=s['state'],code='code')
    assert len(calls)==1

def test_workspace_callback_metadata_is_not_forwarded():
    from urllib.parse import urlsplit,parse_qs
    target=g.callback({'state':'a'*43,'code':'fixture','hd':'workspace.example','authuser':'0','prompt':'consent','scope':g.SCOPE,'future_field':'ignored'})
    assert target.startswith(g.RETURN+'?')
    assert parse_qs(urlsplit(target).query)=={'state':['a'*43],'code':['fixture']}


def test_send_authorization_is_incremental_and_requires_both_scopes(app,monkeypatch):
    connect(app,monkeypatch)
    previous=copy.deepcopy(app.rows['a']['google_connection'])
    s=run(app,'gmail_send_start',consent=True)
    q=parse_qs(urlsplit(s['authorization_url']).query)
    assert set(q['scope'][0].split())=={'openid','email',g.GMAIL_SCOPE,g.GMAIL_SEND_SCOPE}
    assert q['include_granted_scopes']==['true']
    assert app.rows['a']['google_connection']==previous
    with pytest.raises(Rejected):run(app,'finish',state=s['state'],code='code')
    assert app.rows['a']['google_connection']==previous
    assert not run(app,'status')['google']['gmail_sendable']
def test_disconnect_removes_event_watches_and_attempts(app,monkeypatch):
    from guduu_personal.connectors import google_event_inbox as inbox
    connect(app,monkeypatch);inbox.install(app.db)
    inbox.bind(app.db,'a','g','gmail','test@example.invalid','projects/p/subscriptions/s','',int(g.time.time())+3600,1)
    inbox.bind(app.db,'b','g','calendar','route-b','resource','t'*40,int(g.time.time())+3600,0)
    app.db.execute("INSERT INTO personal_google_watch_attempts VALUES('a','calendar','pending')")
    run(app,'disconnect')
    assert app.db.execute('SELECT actor FROM personal_google_watches').fetchall()==[('b',)]
    assert app.db.execute('SELECT count(*) FROM personal_google_watch_attempts').fetchone()[0]==0


@pytest.mark.parametrize('returned', [
    [g.GMAIL_SCOPE, 'email', 'openid', 'profile'],
    [g.GMAIL_SCOPE, 'email', 'openid'],
    [g.GMAIL_SCOPE, 'email', 'openid', 'profile', g.SCOPE],
    [g.SCOPE, 'email', 'openid', 'profile'],
])
def test_refresh_preserves_fingerprint_only_for_equivalent_grants(app, monkeypatch, returned):
    from guduu_personal.billing import task_budget
    original = ['openid', 'email', 'profile', g.GMAIL_SCOPE]
    account = app.rows['a'] = dict(google_connection=dict(
        client=CFG['client_id'], generation='original', scopes=original.copy(),
        refresh_token='refresh-fixture', access_token='expired-fixture', expires=0))
    before = task_budget.account_fingerprint(account)
    monkeypatch.setattr(g, 'call', lambda *args, **kw: dict(
        access_token='new-access-fixture', expires_in=3600, scope=' '.join(returned)))
    assert g.access(app, 'a') == ('new-access-fixture', 'original')
    updated = app.rows['a']
    equivalent = set(returned) == set(original)
    assert updated['google_connection']['scopes'] == (original if equivalent else returned)
    assert (task_budget.account_fingerprint(updated) == before) == equivalent
