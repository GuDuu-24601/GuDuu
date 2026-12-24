# SPDX-FileCopyrightText: 2026 GUDUUOS INC.
# SPDX-License-Identifier: AGPL-3.0-only
import copy,sqlite3
from contextlib import contextmanager
from urllib.parse import parse_qs,urlsplit
import pytest
from guduu_personal.connectors import slack_connection as n
CFG={'enabled':True,'client_id':'123456789.123456789','client_secret':'fixture-secret','redirect_uri':'https://app.guduu.co'+n.CALLBACK}
class Rejected(Exception):
 def __init__(self,code,status=400):self.code=code;self.status=status
class App:
 Rejected=Rejected
 def __init__(self):self.rows={};self.actor='a';self.db=sqlite3.connect(':memory:')
 @contextmanager
 def database(self):
  with self.db:yield self.db
 def account(self,c,actor):return copy.deepcopy(self.rows.get(actor,{}))
 def save(self,c,actor,value):self.rows[actor]=copy.deepcopy(value)
 def identify(self):return self.actor
@pytest.fixture
def app(monkeypatch):
 monkeypatch.setattr(n,'config',lambda:CFG);return App()
def run(a,action,**kw):return n.handle(a,a.actor,dict(action='slack_'+action,revision='',**kw))
def token():return {'token_type':'user','access_token':'fixture-access-token','scope':n.SCOPE,'id':'U123456789'}
def fake(method,url,**kw):
 if url.endswith('oauth.v2.access'):return {'ok':True,'authed_user':token(),'team':{'id':'T123456789','name':'Example'}}
 if url.endswith('auth.test'):return {'ok':True,'team_id':'T123456789','user_id':'U123456789','user':'Example'}
 if url.endswith('users.conversations'):return {'ok':True,'channels':[{'id':'C123456789','name':'general'}]}
 if url.endswith('conversations.info'):return {'ok':True,'channel':{'id':'C123456789','is_member':True,'name':'general'}}
 return {'ok':True,'messages':[{'ts':'1.0','text':'fixture message','user':'U123456789'}]}
def connect(a,m):
 m.setattr(n,'call',fake);s=run(a,'start',consent=True);return run(a,'finish',state=s['state'],code='fixture')
def test_user_scope_and_state_actor_bound(app,monkeypatch):
 s=run(app,'start',consent=True);q=parse_qs(urlsplit(s['authorization_url']).query)
 assert q['user_scope']==[n.SCOPE] and 'scope' not in q and 'client_secret' not in q
 app.actor='b'
 with pytest.raises(Rejected):run(app,'finish',state=s['state'],code='fixture')
 app.actor='a';monkeypatch.setattr(n,'call',fake)
 result=run(app,'finish',state=s['state'],code='fixture');assert result['slack']['readable'] and 'token' not in str(result)
 with pytest.raises(Rejected):run(app,'finish',state=s['state'],code='fixture')
def test_bot_or_missing_scope_rejected():
 with pytest.raises(n.Unavailable):n.credentials({**token(),'token_type':'bot'})
 with pytest.raises(n.Unavailable):n.credentials({**token(),'scope':'channels:read'})
def test_two_users_are_isolated(app,monkeypatch):
 connect(app,monkeypatch);app.rows['a']['slack_connection']['access_token']='account-a-token';app.actor='b'
 assert not run(app,'status')['slack']['readable']
 connect(app,monkeypatch);app.rows['b']['slack_connection']['access_token']='account-b-token';seen=[]
 def read(method,url,**kw):seen.append(kw['token']);return fake(method,url,**kw)
 monkeypatch.setattr(n,'call',read);run(app,'list',cursor='');app.actor='a';run(app,'list',cursor='');run(app,'disconnect');app.actor='b'
 assert seen==['account-b-token','account-a-token'] and run(app,'status')['slack']['readable']
def test_disconnect_during_read_discards(app,monkeypatch):
 connect(app,monkeypatch)
 def read(method,url,**kw):run(app,'disconnect');return fake(method,url,**kw)
 monkeypatch.setattr(n,'call',read)
 with pytest.raises(Rejected):run(app,'list',cursor='')
def test_disconnect_during_exchange_discards(app,monkeypatch):
 s=run(app,'start',consent=True)
 def read(method,url,**kw):run(app,'disconnect');return fake(method,url,**kw)
 monkeypatch.setattr(n,'call',read)
 with pytest.raises(Rejected):run(app,'finish',state=s['state'],code='fixture')
def test_history_cache_and_workspace_rate_limit(app,monkeypatch):
 connect(app,monkeypatch);seen=[]
 def read(method,url,**kw):seen.append(url);return fake(method,url,**kw)
 monkeypatch.setattr(n,'call',read)
 assert run(app,'history',channel='C123456789')['slack_result']['items'][0]['text']=='fixture message'
 expiry=app.rows['a']['slack_connection']['history_cache']['expires']
 run(app,'history',channel='C123456789')
 assert app.rows['a']['slack_connection']['history_cache']['expires']==expiry
 assert sum(u.endswith('conversations.history') for u in seen)==1
 app.actor='b';connect(app,monkeypatch)
 with pytest.raises(Rejected) as e:run(app,'history',channel='C123456789')
 assert e.value.status==429
@pytest.mark.parametrize('info',[{'is_member':False},{'is_member':True,'is_private':True},{'is_member':True,'is_archived':True}])
def test_private_or_left_channel_never_read(app,monkeypatch,info):
 connect(app,monkeypatch);monkeypatch.setattr(n,'call',lambda *a,**k:{'channel':info})
 with pytest.raises(Rejected):run(app,'history',channel='C123456789')
def test_recent_refresh_lock_is_busy_and_stale_lock_is_recovered(app,monkeypatch):
 connect(app,monkeypatch);g=app.rows['a']['slack_connection'];g.update(expires=0,refresh_token='old-refresh-token',refreshing=n.time.time())
 monkeypatch.setattr(n,'call',lambda *a,**k:pytest.fail('must not refresh concurrently'))
 with pytest.raises(n.Unavailable,match='SLACK_REFRESH_BUSY'):n.access(app,'a')
 assert run(app,'status')['slack']['status']=='connected'
 app.rows['a']['slack_connection']['refreshing']=n.time.time()-120
 monkeypatch.setattr(n,'call',lambda *a,**k:{**token(),'refresh_token':'new-refresh-token','expires_in':43200})
 assert n.access(app,'a')[0]=='fixture-access-token'
 assert app.rows['a']['slack_connection']['refresh_token']=='new-refresh-token'
@pytest.mark.parametrize('code,status',[('SLACK_UNAVAILABLE','connected'),('SLACK_RATE_LIMITED','connected'),('SLACK_REQUEST_FAILED','connected'),('SLACK_AUTH_REJECTED','reauth')])
def test_only_rejected_grant_requires_reauth(app,monkeypatch,code,status):
 connect(app,monkeypatch);app.rows['a']['slack_connection'].update(expires=0,refresh_token='old-refresh-token')
 def fail(*a,**k):raise n.Unavailable(code)
 monkeypatch.setattr(n,'call',fail)
 with pytest.raises(n.Unavailable):n.access(app,'a')
 assert run(app,'status')['slack']['status']==status
 assert 'refreshing' not in app.rows['a']['slack_connection']
def test_refresh_rotation(app,monkeypatch):
 connect(app,monkeypatch);app.rows['a']['slack_connection'].update(expires=0,refresh_token='old-refresh-token')
 def rotate(method,url,**kw):return {**token(),'refresh_token':'new-refresh-token','expires_in':43200} if url.endswith('oauth.v2.access') else fake(method,url,**kw)
 monkeypatch.setattr(n,'call',rotate);run(app,'list',cursor='');assert app.rows['a']['slack_connection']['refresh_token']=='new-refresh-token'
def test_callback_endpoint_and_input_bounds(app,monkeypatch):
 assert n.callback({'state':'a'*43,'code':'fixture'}).startswith(n.RETURN+'?')
 with pytest.raises(ValueError):n.callback({'state':'bad','code':'fixture'})
 with pytest.raises(n.Unavailable):n.call('GET','https://evil.test')
 with pytest.raises(Rejected):run(app,'list',cursor='x'*2049)
 with pytest.raises(Rejected):run(app,'history',channel='D123456789')
def test_disabled_consent_and_mismatch(app,monkeypatch):
 with pytest.raises(Rejected):run(app,'start',consent=False)
 s=run(app,'start',consent=True)
 def mismatch(method,url,**kw):return {'team_id':'TWRONG','user_id':'U123456789'} if url.endswith('auth.test') else fake(method,url,**kw)
 monkeypatch.setattr(n,'call',mismatch)
 with pytest.raises(Rejected):run(app,'finish',state=s['state'],code='fixture')
 monkeypatch.setattr(n,'config',lambda:None)
 assert not run(app,'status')['slack']['configured']
@pytest.mark.parametrize('payload,code',[(b'{"ok":false,"error":"invalid_refresh_token"}','SLACK_AUTH_REJECTED'),(b'{"ok":false,"error":"internal_error"}','SLACK_REQUEST_FAILED')])
def test_token_endpoint_auth_errors_are_classified(app,monkeypatch,payload,code):
 class Response:
  status_code=200
  def iter_bytes(self):return iter([payload])
 class Client:
  def __init__(self,**kw):pass
  def __enter__(self):return self
  def __exit__(self,*a):return False
  @contextmanager
  def stream(self,*a,**kw):yield Response()
 monkeypatch.setattr(n.httpx,'Client',Client)
 with pytest.raises(n.Unavailable,match=code):n.call('POST','https://slack.com/api/oauth.v2.access',data={})
