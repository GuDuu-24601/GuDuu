# SPDX-FileCopyrightText: 2026 GUDUUOS INC.
# SPDX-License-Identifier: AGPL-3.0-only
"""Provider fixtures only; no GitHub issue is created by these tests."""
import copy
import json
import sqlite3
import time
from contextlib import contextmanager
from types import SimpleNamespace
import pytest
from guduu_personal.connectors import github_write as w
from guduu_personal.connectors import connector_write_journal as journal
from test_connector_write_journal import Rejected

@pytest.fixture
def service(monkeypatch):
    db=sqlite3.connect(':memory:');db.row_factory=sqlite3.Row;journal.install(db)
    account={'enabled':True,'github_connection':{'token':'ghu_fixture','expires':time.time()+3600,'client':'fixtureclient','revision':'binding','user_id':12,'login':'owner','selected':'owner/repo'}}
    @contextmanager
    def database():
        with db:yield db
    app=SimpleNamespace(database=database,identify=lambda:'one',Rejected=Rejected,account=lambda c,a:account,seal=lambda a,k,v:json.dumps(v),unseal=lambda a,k,v:json.loads(v))
    monkeypatch.setattr(w.github,'client_id',lambda:'fixtureclient')
    monkeypatch.setattr(w.github,'configuration',lambda:{'app_slug':'fixture-app'})
    monkeypatch.delenv('PERSONAL_GITHUB_APP_SLUG',raising=False)
    monkeypatch.setattr(w.github,'renew',lambda *args:None)
    meta={'id':99,'full_name':'owner/repo','has_issues':True,'private':True}
    state={'permissions':'write','meta':meta,'posts':[],'issue':None,'lost':False}
    def call(method,path,**kw):
        assert method=='GET'
        if path=='/user/installations?per_page=100':return {'installations':[{'id':5,'app_slug':'fixture-app','permissions':{'issues':state['permissions']}}]}
        if path.startswith('/user/installations/5/repositories?'):return {'total_count':1,'repositories':[{'id':99,'full_name':'owner/repo'}]}
        if path=='/repos/owner/repo':return copy.deepcopy(state['meta'])
        if path=='/repos/owner/repo/issues/8':return copy.deepcopy(state['issue'])
        raise AssertionError(path)
    def create(access,repo,title,text):
        state['posts'].append((repo,title,text))
        state['issue']={'id':88,'number':8,'title':title,'body':text,'user':{'id':12},'repository_url':'https://api.github.com/repos/owner/repo'}
        if state['lost']:raise TimeoutError()
        return copy.deepcopy(state['issue'])
    monkeypatch.setattr(w.github,'call',call);monkeypatch.setattr(w,'create_issue',create)
    yield app,account,state
    db.close()


def prepare(app):return journal.prepare(app,'one','a'*32,w.OPERATION,{'repository':'owner/repo','title':'Exact title','text':'Exact body'},w)

def test_prepare_confirm_and_readback_are_separate_and_repeat_is_read_only(service):
    app,_,s=service;p=prepare(app);assert not s['posts']
    result=journal.confirm(app,'one','a'*32,p['digest'],True,w)
    assert result['state']=='verified' and result['receipt']['number']==8
    assert journal.confirm(app,'one','a'*32,p['digest'],True,w)['state']=='verified'
    assert len(s['posts'])==1

@pytest.mark.parametrize('change',[{'archived':True},{'has_issues':False},{'id':100},{'full_name':'other/repo'}])
def test_changed_repository_rejects_before_write(service,change):
    app,_,s=service;p=prepare(app);s['meta'].update(change)
    with pytest.raises(w.github.Unavailable):journal.confirm(app,'one','a'*32,p['digest'],True,w)
    assert not s['posts']

def test_read_permission_does_not_authorize_issue_creation(service):
    app,_,s=service;s['permissions']='read'
    with pytest.raises(w.github.Unavailable):prepare(app)
    assert not s['posts']

def test_changed_selection_invalidates_confirmation(service):
    app,a,s=service;p=prepare(app);a['github_connection']['selected']='owner/other'
    with pytest.raises(Rejected):journal.confirm(app,'one','a'*32,p['digest'],True,w)
    assert not s['posts']

def test_target_change_inside_dispatch_is_not_dispatched(service,monkeypatch):
    app,_,s=service;p=prepare(app)
    real=w.preflight;calls=[]
    def preflight(*args):
        calls.append(1)
        # The adapter's own re-preflight inside dispatch sees an archived repository.
        if len(calls)==2:s['meta']['archived']=True
        return real(*args)
    monkeypatch.setattr(w,'preflight',preflight)
    result=journal.confirm(app,'one','a'*32,p['digest'],True,w)
    assert len(calls)==2
    assert (result['state'],result.get('failure'))==('failed','GITHUB_REPOSITORY_UNAVAILABLE')
    assert not s['posts']

def test_lost_creation_response_never_guesses_identity_or_replays(service):
    app,_,s=service;p=prepare(app);s['lost']=True
    assert journal.confirm(app,'one','a'*32,p['digest'],True,w)['state']=='uncertain'
    assert journal.recover(app,'one','a'*32,w)['state']=='uncertain'
    assert journal.confirm(app,'one','a'*32,p['digest'],True,w)['state']=='uncertain'
    assert len(s['posts'])==1

@pytest.mark.parametrize('change',[{'user':{'id':13}},{'body':'changed'},{'repository_url':'https://api.github.com/repos/other/repo'},{'id':89},{'pull_request':{}}])
def test_readback_requires_original_identity_and_exact_content(service,monkeypatch,change):
    app,_,s=service;p=prepare(app)
    read=w.readback;monkeypatch.setattr(w,'readback',lambda *args:None)
    assert journal.confirm(app,'one','a'*32,p['digest'],True,w)['state']=='uncertain'
    s['issue'].update(change);monkeypatch.setattr(w,'readback',read)
    assert journal.recover(app,'one','a'*32,w)['state']=='uncertain'
    assert len(s['posts'])==1

@pytest.mark.parametrize('status',[201,302,403])
def test_issue_http_uses_fixed_json_endpoint_and_never_follows_redirects(monkeypatch,status):
    import httpx
    seen=[];original=httpx.Client
    def transport(request):
        seen.append(request)
        assert request.method=='POST' and str(request.url)=='https://api.github.com/repos/owner/repo/issues'
        assert json.loads(request.content)=={'title':'Title','body':'Body'}
        return httpx.Response(status,json={'id':88,'number':8},headers={'location':'https://example.com/should-not-follow'})
    def client(**kwargs):
        assert kwargs['follow_redirects'] is False and kwargs['trust_env'] is False
        return original(**kwargs,transport=httpx.MockTransport(transport))
    monkeypatch.setattr(w.httpx,'Client',client)
    if status==201:assert w.create_issue('fixture','owner/repo','Title','Body')['id']==88
    else:
        with pytest.raises(w.github.Unavailable):w.create_issue('fixture','owner/repo','Title','Body')
    assert len(seen)==1
